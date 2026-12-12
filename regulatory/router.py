from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response

from regulatory.models import (
    AuditEvent,
    IngestionJob,
    IngestionProgress,
    IngestionStage,
    IngestionStatus,
    IngestionRequest,
    JobResponse,
    JobStatus,
    JobType,
    RegulationStatus,
    RegulationType,
    SourceSpan,
)
from regulatory.repositories import InMemoryAuditRepo, InMemoryJobRepo, InMemoryRegulationRepo

router = APIRouter(prefix="/v1", tags=["regulations"])
STAGES = [IngestionStage.fetch, IngestionStage.normalize_ocr, IngestionStage.version,
          IngestionStage.extract_obligations, IngestionStage.index]


def _tenant(request: Request) -> str:
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(status_code=404, detail="Resource not found")
    return str(tenant_id)


def _services(request: Request):
    state = request.app.state
    return state.regulation_repo, state.ingestion_jobs, state.audit_repo, state.ingestion_service, state.job_manager


def _audit(repo: InMemoryAuditRepo, tenant_id: str, event_type: str,
           resource_id: str | None = None, payload: dict | None = None) -> None:
    repo.append(AuditEvent(event_id=f"evt_{uuid.uuid4().hex[:12]}", tenant_id=tenant_id,
                           event_type=event_type, resource_id=resource_id, payload=payload or {}))


def _job_response(job: IngestionJob):
    return {
        "job_id": job.job_id, "status": job.status.value,
        "current_stage": job.current_stage.value if job.current_stage else None,
        "progress": {stage.value: value for stage, value in job.progress.stages.items()},
        "created_at": job.created_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "error": job.error,
    }


async def _run_ingestion(job: IngestionJob, repo: InMemoryRegulationRepo,
                         jobs: InMemoryJobRepo, ingestion_service, upload_content: bytes | None = None) -> None:
    job.status = IngestionStatus.running
    job.started_at = datetime.now(timezone.utc)
    jobs.save_job(job)
    try:
        for stage in STAGES[:3]:
            job.current_stage = stage
            job.progress.stages[stage] = 100
            jobs.save_job(job)
            await asyncio.sleep(0)
        if job.upload_name:
            result = await asyncio.to_thread(
                ingestion_service.ingest_bytes, job.tenant_id, upload_content,
                filename=job.upload_name, source_url=job.source_url, title=job.upload_name,
            )
        elif job.source_id:
            result = await asyncio.to_thread(ingestion_service.ingest_source_id, job.tenant_id, job.source_id)
        else:
            result = await asyncio.to_thread(ingestion_service.ingest_url, job.tenant_id, job.source_url)
        job.result_id = result.id
        for stage in STAGES[3:]:
            job.current_stage = stage
            job.progress.stages[stage] = 100
            jobs.save_job(job)
            await asyncio.sleep(0)
        job.status = IngestionStatus.succeeded
    except Exception as exc:
        job.status = IngestionStatus.failed
        # Keep internal details out of the API-facing error field.
        job.error = "Ingestion could not be completed"
    finally:
        job.completed_at = datetime.now(timezone.utc)
        jobs.save_job(job)


@router.post(
    "/regulations/ingestions",
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": {"oneOf": [
                    {"type": "object", "required": ["source_url"], "properties": {
                        "source_url": {"type": "string", "format": "uri"}}},
                    {"type": "object", "required": ["source_id"], "properties": {
                        "source_id": {"type": "string"}}},
                ]}, "example": {"source_id": "123"}},
                "application/pdf": {"schema": {"type": "string", "format": "binary"}},
            },
        },
        "responses": {202: {"description": "Ingestion queued", "content": {"application/json": {
            "example": {"job_id": "job_123", "status_url": "/v1/regulations/ingestions/job_123"}
        }}}},
    },
)
async def trigger_ingestion(request: Request, response: Response,
                            filename: str | None = Query(default=None)):
    tenant_id = _tenant(request)
    repo, jobs, audits, service, _ = _services(request)
    idem = request.headers.get("Idempotency-Key")
    existing = jobs.get_by_idempotency_key(tenant_id, idem) if idem else None
    if existing:
        _audit(audits, tenant_id, "ingestion.triggered", existing.job_id,
               {"idempotent_replay": True})
        return {"job_id": existing.job_id, "status_url": f"/v1/regulations/ingestions/{existing.job_id}"}

    content_type = request.headers.get("content-type", "").split(";")[0].lower()
    source_url = source_id = upload_name = None
    upload_content = None
    if content_type == "application/json":
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "Invalid JSON request body") from exc
        try:
            parsed = IngestionRequest.model_validate(body)
        except Exception as exc:
            raise HTTPException(422, "Provide exactly one valid source_url or source_id") from exc
        source_url = str(parsed.source_url) if parsed.source_url else None
        source_id = parsed.source_id
    elif content_type in ("application/pdf", "application/octet-stream"):
        upload_content = await request.body()
        upload_name = filename or request.headers.get("x-filename") or "regulation.pdf"
        if not upload_content:
            raise HTTPException(400, "Uploaded file is empty")
    else:
        raise HTTPException(400, "Use JSON source_url/source_id or upload PDF bytes")

    job_id = f"job_{uuid.uuid4().hex[:12]}"
    job = IngestionJob(job_id=job_id, tenant_id=tenant_id, source_url=source_url,
                       source_id=source_id, upload_name=upload_name, idempotency_key=idem,
                       progress=IngestionProgress(stages={stage: 0 for stage in STAGES}))
    # Raw upload bytes stay only in the in-process task closure, not persisted in job metadata.
    jobs.save_job(job)
    _audit(audits, tenant_id, "ingestion.triggered", job_id,
           {"source_url": source_url, "source_id": source_id, "filename": upload_name})
    task_job = job.model_copy(deep=True)
    asyncio.create_task(_run_ingestion(task_job, repo, jobs, service, upload_content))
    return {"job_id": job_id, "status_url": f"/v1/regulations/ingestions/{job_id}"}


@router.get("/regulations/ingestions/{job_id}", openapi_extra={"responses": {200: {"content": {
    "application/json": {"example": {"job_id": "job_123", "status": "running",
        "current_stage": "normalize/OCR", "progress": {"fetch": 100, "normalize/OCR": 0},
        "created_at": "2026-12-11T10:00:00Z", "started_at": "2026-12-11T10:00:01Z",
        "completed_at": None, "error": None}}
}}}})
async def get_ingestion(job_id: str, request: Request):
    tenant_id = _tenant(request)
    _, jobs, _, _, _ = _services(request)
    job = jobs.get_job(tenant_id, job_id)
    if job is None:
        raise HTTPException(404, "Resource not found")
    return _job_response(job)


@router.get("/regulations", openapi_extra={"responses": {200: {"content": {
    "application/json": {"example": {"items": [], "page": 1, "page_size": 20, "total": 0}}
}}}})
async def list_regulations(request: Request, type: RegulationType | None = None,
                           status: RegulationStatus | None = None, date: str | None = None,
                           topic: str | None = None, nbfc_layer: str | None = None,
                           page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    tenant_id = _tenant(request)
    repo, *_ = _services(request)
    values = repo.list_regulations(tenant_id)
    if type:
        values = [item for item in values if item.document_type == type]
    if status:
        values = [item for item in values if item.status == status]
    if date:
        values = [item for item in values if item.publication_date and item.publication_date.isoformat() == date]
    if topic:
        values = [item for item in values if item.topic and topic.lower() in item.topic.lower()]
    if nbfc_layer:
        values = [item for item in values if nbfc_layer in item.nbfc_layer]
    values.sort(key=lambda item: (item.created_at, item.id), reverse=True)
    total = len(values)
    start = (page - 1) * page_size
    return {"items": [item.model_dump(mode="json") for item in values[start:start + page_size]],
            "page": page, "page_size": page_size, "total": total}


@router.get("/regulations/{regulation_id}", openapi_extra={"responses": {200: {"content": {
    "application/json": {"example": {"id": "rbi:123-v1", "title": "Sample regulation",
        "document_type": "circular", "source": "local fixture", "content_hash": "<sha256>",
        "version": 1, "status": "active", "versions": []}}
}}}})
async def get_regulation(regulation_id: str, request: Request):
    tenant_id = _tenant(request)
    repo, *_ = _services(request)
    item = repo.get_regulation(tenant_id, regulation_id)
    if item is None:
        raise HTTPException(404, "Resource not found")
    versions = [reg.model_dump(mode="json") for reg in repo.list_regulations(tenant_id)
                if reg.source_url == item.source_url]
    return {**item.model_dump(mode="json"), "versions": sorted(versions, key=lambda x: x["version"])}


@router.get("/regulations/{regulation_id}/clauses", openapi_extra={"responses": {200: {"content": {
    "application/json": {"example": {"regulation_id": "rbi:123-v1", "clauses": [
        {"id": "45", "text": "Exact normalized source text.",
         "source_span": {"page": 2, "char_start": 120, "char_end": 149}, "obligations": []}]}}
}}}})
async def get_regulation_clauses(regulation_id: str, request: Request):
    tenant_id = _tenant(request)
    repo, *_ = _services(request)
    clauses = repo.list_clauses(tenant_id, regulation_id)
    if clauses is None:
        raise HTTPException(404, "Resource not found")
    return {"regulation_id": regulation_id,
            "clauses": [item.model_dump(mode="json") for item in clauses]}


@router.get("/jobs/{job_id}", response_model=JobResponse, openapi_extra={"responses": {200: {"content": {
    "application/json": {"example": {"job_id": "job_123", "job_type": "ingestion", "status": "succeeded",
        "current_stage": "index", "progress": {"index": 100},
        "created_at": "2026-12-11T10:00:00Z", "started_at": "2026-12-11T10:00:01Z",
        "completed_at": "2026-12-11T10:00:03Z", "result_id": "rbi:123-v1", "error": None}}
}}}})
async def get_job(job_id: str, request: Request):
    tenant_id = _tenant(request)
    _, jobs, _, _, manager = _services(request)
    ingestion = jobs.get_job(tenant_id, job_id)
    if ingestion:
        return JobResponse(
            job_id=ingestion.job_id, job_type=JobType.ingestion,
            status=ingestion.status.value, current_stage=ingestion.current_stage.value if ingestion.current_stage else None,
            progress={stage.value: value for stage, value in ingestion.progress.stages.items()},
            created_at=ingestion.created_at, started_at=ingestion.started_at,
            completed_at=ingestion.completed_at, result_id=ingestion.result_id, error=ingestion.error,
        )
    job = manager.get(tenant_id, job_id)
    if job is None:
        raise HTTPException(404, "Resource not found")
    return JobResponse(**job.model_dump(exclude={"tenant_id"}))
