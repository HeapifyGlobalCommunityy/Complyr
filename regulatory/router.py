from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from app.celery_app import celery_app

from regulatory.models import (
    AuditEvent,
    IngestionJob,
    JobResponse,
    JobStatus,
    JobType,
    RegulationStatus,
    RegulationType,
    SourceSpan,
)
from regulatory.repositories import InMemoryAuditRepo, InMemoryJobRepo, InMemoryRegulationRepo

router = APIRouter(prefix="/v1", tags=["regulations"])


def _tenant(request: Request) -> str:
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(status_code=404, detail="Resource not found")
    return str(tenant_id)


def _services(request: Request):
    state = request.app.state
    return state.regulation_repo, state.ingestion_jobs, state.audit_repo, state.ingestion_service, state.job_manager


def _sync_crawler_documents(request: Request, tenant_id: str) -> None:
    """Make documents saved by the shared crawler visible in the regulation API."""
    sync = getattr(request.app.state.ingestion_service, "sync_crawler_documents", None)
    if sync:
        sync(tenant_id)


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


def _crawler_task_state(job_id: str) -> tuple[str, str | None, dict | None]:
    """Return the Celery state without exposing internal exception details."""
    task = celery_app.AsyncResult(job_id)
    state = task.state.upper()
    status = {"PENDING": "queued", "RECEIVED": "queued", "STARTED": "running",
              "RETRY": "running", "SUCCESS": "succeeded", "FAILURE": "failed"}.get(state, "running")
    result = task.result if state == "SUCCESS" and isinstance(task.result, dict) else None
    error = "Crawler could not complete" if state == "FAILURE" else None
    return status, error, result


@router.post(
    "/regulations/ingestions",
    status_code=202,
    openapi_extra={
        "responses": {202: {"description": "Ingestion queued", "content": {"application/json": {
            "example": {"job_id": "job_123", "status_url": "/v1/regulations/ingestions/job_123"}
        }}}},
    },
)
async def trigger_ingestion(request: Request):
    """Queue the configured RBI crawler; callers do not supply document URLs or PDFs."""
    tenant_id = _tenant(request)
    _, jobs, audits, _, _ = _services(request)
    idem = request.headers.get("Idempotency-Key")
    existing = jobs.get_by_idempotency_key(tenant_id, idem) if idem else None
    if existing:
        _audit(audits, tenant_id, "ingestion.triggered", existing.job_id,
               {"idempotent_replay": True})
        return {"job_id": existing.job_id, "status_url": f"/v1/regulations/ingestions/{existing.job_id}"}

    task = celery_app.send_task("app.tasks.crawl_rbi_task")
    job = IngestionJob(job_id=task.id, tenant_id=tenant_id, idempotency_key=idem)
    jobs.save_job(job)
    _audit(audits, tenant_id, "ingestion.triggered", task.id, {"source": "configured_rbi_crawler"})
    return {"job_id": task.id, "status_url": f"/v1/regulations/ingestions/{task.id}"}


@router.get("/regulations/ingestions/{job_id}", openapi_extra={"responses": {200: {"content": {
    "application/json": {"example": {"job_id": "job_123", "status": "running",
        "current_stage": None, "progress": {}, "result": None,
        "created_at": "2026-12-11T10:00:00Z", "started_at": "2026-12-11T10:00:01Z",
        "completed_at": None, "error": None}}
}}}})
async def get_ingestion(job_id: str, request: Request):
    tenant_id = _tenant(request)
    _, jobs, _, _, _ = _services(request)
    job = jobs.get_job(tenant_id, job_id)
    if job is None:
        raise HTTPException(404, "Resource not found")
    status, error, result = _crawler_task_state(job_id)
    return {**_job_response(job), "status": status, "result": result, "error": error}


@router.get("/regulations", openapi_extra={"responses": {200: {"content": {
    "application/json": {"example": {"items": [], "page": 1, "page_size": 20, "total": 0}}
}}}})
async def list_regulations(request: Request, type: RegulationType | None = None,
                           status: RegulationStatus | None = None, date: str | None = None,
                           topic: str | None = None, nbfc_layer: str | None = None,
                           page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    tenant_id = _tenant(request)
    _sync_crawler_documents(request, tenant_id)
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
    _sync_crawler_documents(request, tenant_id)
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
    _sync_crawler_documents(request, tenant_id)
    repo, *_ = _services(request)
    clauses = repo.list_clauses(tenant_id, regulation_id)
    if clauses is None:
        raise HTTPException(404, "Resource not found")
    return {"regulation_id": regulation_id,
            "clauses": [item.model_dump(mode="json") for item in clauses]}


@router.get("/jobs/{job_id}", response_model=JobResponse, openapi_extra={"responses": {200: {"content": {
    "application/json": {"example": {"job_id": "job_123", "job_type": "ingestion", "status": "succeeded",
        "current_stage": None, "progress": {},
        "created_at": "2026-12-11T10:00:00Z", "started_at": None,
        "completed_at": None, "result_id": None, "error": None}}
}}}})
async def get_job(job_id: str, request: Request):
    tenant_id = _tenant(request)
    _, jobs, _, _, manager = _services(request)
    ingestion = jobs.get_job(tenant_id, job_id)
    if ingestion:
        status, error, _ = _crawler_task_state(job_id)
        return JobResponse(
            job_id=ingestion.job_id, job_type=JobType.ingestion,
            status=status, current_stage=ingestion.current_stage.value if ingestion.current_stage else None,
            progress={stage.value: value for stage, value in ingestion.progress.stages.items()},
            created_at=ingestion.created_at, started_at=ingestion.started_at,
            completed_at=ingestion.completed_at, result_id=ingestion.result_id, error=error,
        )
    job = manager.get(tenant_id, job_id)
    if job is None:
        raise HTTPException(404, "Resource not found")
    return JobResponse(**job.model_dump(exclude={"tenant_id"}))
