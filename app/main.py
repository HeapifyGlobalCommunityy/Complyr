from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import desc, func, select

from app.authorization import required_scope_for_request
from app.celery_app import celery_app
from app.auth import authenticate_api_key
from app.db import SessionLocal, init_db
from app.models import Document, DocumentVersion, IngestionFailure, PipelineRunRecord, TextChunk
from app.semantic_diff.router import router as semantic_diff_router
from orchestration.api import router as orchestration_router
from team3_remediation.api import router as remediation_router
from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.ports import (
    NemotronLLMClient,
    PostgresCorpusRepo,
    PostgresTenantGraphRepo,
    PostgresVerificationStore,
)
from verifier_agent.verifier.router import router as verifier_router


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    init_db()
    fastapi_app.state.verifier = VerifierAgent(
        corpus=PostgresCorpusRepo(),
        graph=PostgresTenantGraphRepo(),
        llm=NemotronLLMClient(),
        store=PostgresVerificationStore(),
    )
    yield


app = FastAPI(
    title="Complyr - RBI Compliance Operating System",
    version="0.4.0",
    description=(
        "Unified Compliance OS API: Ingestion, Semantic Differentiator, "
        "Verifier, Remediation & Human Review, and Orchestration (Applicability runs as sidecar)."
    ),
    lifespan=lifespan,
)


@app.middleware("http")
async def api_key_authentication(request: Request, call_next):
    # Health and interactive schema are operational/public. All application
    # endpoints require a tenant-bound API key; X-Tenant-ID is never trusted.
    public_paths = {"/health", "/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"}
    if request.url.path in public_paths or request.method == "OPTIONS":
        return await call_next(request)

    authorization = request.headers.get("Authorization", "")
    scheme, _, raw_key = authorization.partition(" ")
    if scheme.lower() != "bearer" or not raw_key:
        return JSONResponse(
            {"detail": "A valid Complyr API key is required"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    with SessionLocal() as session:
        principal = authenticate_api_key(session, raw_key)
    if principal is None:
        return JSONResponse(
            {"detail": "Invalid, expired, or revoked API key"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    required_scope = required_scope_for_request(request.url.path, request.method)
    if required_scope is None:
        return JSONResponse({"detail": "No authorization scope is configured for this endpoint"}, status_code=403)
    if required_scope and required_scope not in principal.scopes:
        return JSONResponse({"detail": f"API key lacks required scope: {required_scope}"}, status_code=403)

    request.state.tenant_id = principal.tenant_id
    request.state.api_key_id = principal.key_id
    request.state.permission = principal.permission
    request.state.scopes = principal.scopes
    return await call_next(request)


app.include_router(semantic_diff_router)
app.include_router(orchestration_router)
app.include_router(verifier_router)
app.include_router(remediation_router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/internal/auth/me", include_in_schema=False)
def authenticated_principal(request: Request):
    """Return the principal authenticated by this request's bearer key.

    Used by the Applicability sidecar so both services validate the same key
    against the same PostgreSQL key store.
    """
    return {
        "tenant_id": request.state.tenant_id,
        "api_key_id": request.state.api_key_id,
        "permission": request.state.permission,
        "scopes": list(request.state.scopes),
    }


@app.post("/crawl")
def start_crawl():
    task = celery_app.send_task("app.tasks.crawl_rbi_task")
    return {"task_id": task.id, "status": "queued"}


@app.get("/documents")
def list_documents(limit: int = Query(default=50, ge=1, le=200)):
    with SessionLocal() as session:
        docs = session.scalars(select(Document).order_by(desc(Document.first_seen_at)).limit(limit)).all()
        result = []
        for doc in docs:
            version = session.scalar(
                select(DocumentVersion).where(DocumentVersion.document_id == doc.id).order_by(desc(DocumentVersion.fetched_at)).limit(1)
            )
            result.append({
                "id": doc.id,
                "title": doc.title,
                "source_url": doc.source_url,
                "source_page_url": doc.source_page_url,
                "source_name": doc.source_name,
                "version_id": version.id if version else None,
                "sha256": version.sha256 if version else None,
                "publication_date": version.publication_date.isoformat() if version and version.publication_date else None,
                "fetched_at": version.fetched_at.isoformat() if version else None,
                "page_count": version.page_count if version else None,
                "extraction_method": version.extraction_method if version else None,
            })
        return {"documents": result}


@app.get("/documents/{document_id}/versions")
def list_document_versions(document_id: int):
    """Return the stored versions for one document, newest first."""
    with SessionLocal() as session:
        doc = session.get(Document, document_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")

        versions = session.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(desc(DocumentVersion.fetched_at), desc(DocumentVersion.id))
        ).all()

        return {
            "document_id": doc.id,
            "title": doc.title,
            "source_url": doc.source_url,
            "versions": [
                {
                    "version_id": version.id,
                    "sha256": version.sha256,
                    "publication_date": version.publication_date.isoformat() if version.publication_date else None,
                    "fetched_at": version.fetched_at.isoformat(),
                    "page_count": version.page_count,
                    "extraction_method": version.extraction_method,
                }
                for version in versions
            ],
        }


@app.get("/documents/{document_id}/versions/{version_id}/quality")
def get_version_quality(document_id: int, version_id: int):
    """Return page-level OCR/text signals to help reviewers spot weak extraction."""
    with SessionLocal() as session:
        version = session.scalar(select(DocumentVersion).where(
            DocumentVersion.id == version_id,
            DocumentVersion.document_id == document_id,
        ))
        if version is None:
            raise HTTPException(status_code=404, detail="Document version not found")
        pages = version.page_quality or []
        return {
            "document_id": document_id,
            "version_id": version_id,
            "pages_review_recommended": sum(bool(page.get("low_text")) for page in pages),
            "pages": pages,
        }


@app.get("/quality-review")
def quality_review(limit: int = Query(default=50, ge=1, le=200)):
    """List stored PDF pages whose extracted text is unusually short."""
    with SessionLocal() as session:
        versions = session.scalars(
            select(DocumentVersion).where(DocumentVersion.page_quality.is_not(None))
            .order_by(desc(DocumentVersion.fetched_at)).limit(limit)
        ).all()
        flagged = []
        for version in versions:
            pages = [page for page in (version.page_quality or []) if page.get("low_text")]
            if pages:
                doc = session.get(Document, version.document_id)
                flagged.append({
                    "document_id": version.document_id,
                    "version_id": version.id,
                    "title": doc.title if doc else None,
                    "source_url": doc.source_url if doc else None,
                    "sha256": version.sha256,
                    "pages": pages,
                })
        return {"review_items": flagged}


@app.get("/search")
def search_documents(q: str = Query(min_length=2), limit: int = Query(default=10, ge=1, le=50)):
    with SessionLocal() as session:
        query = func.plainto_tsquery("english", q)
        rank = func.ts_rank(TextChunk.search_vector, query)
        rows = session.execute(
            select(TextChunk, DocumentVersion, Document, rank.label("rank"))
            .join(DocumentVersion, TextChunk.version_id == DocumentVersion.id)
            .join(Document, DocumentVersion.document_id == Document.id)
            .where(TextChunk.search_vector.op("@@")(query))
            .order_by(desc(rank))
            .limit(limit)
        ).all()
        return {
            "query": q,
            "results": [
                {
                    "title": doc.title,
                    "document_id": doc.id,
                    "version_id": version.id,
                    "source_url": doc.source_url,
                    "page_number": chunk.page_number,
                    "section_heading": chunk.section_heading,
                    "char_start": chunk.char_start,
                    "char_end": chunk.char_end,
                    "text": chunk.content,
                    "sha256": version.sha256,
                    "rank": float(score),
                }
                for chunk, version, doc, score in rows
            ],
        }


@app.get("/failures")
def list_failures(limit: int = Query(default=50, ge=1, le=200)):
    with SessionLocal() as session:
        failures = session.scalars(
            select(IngestionFailure).where(IngestionFailure.resolved_at.is_(None)).order_by(desc(IngestionFailure.created_at)).limit(limit)
        ).all()
        return {"failures": [
            {"id": failure.id, "source_url": failure.source_url, "source_name": failure.source_name,
             "error": failure.error, "created_at": failure.created_at.isoformat()}
            for failure in failures
        ]}


@app.post("/failures/{failure_id}/retry", status_code=202)
def retry_failure(failure_id: int):
    with SessionLocal() as session:
        failure = session.get(IngestionFailure, failure_id)
        if failure is None:
            raise HTTPException(status_code=404, detail="Failure not found")
        if failure.resolved_at is not None:
            raise HTTPException(status_code=409, detail="Failure is already resolved")
    task = celery_app.send_task("app.tasks.retry_failure_task", args=[failure_id])
    return {"failure_id": failure_id, "task_id": task.id, "status": "retry_queued"}


@app.post("/failures/{failure_id}/resolve")
def resolve_failure(failure_id: int):
    with SessionLocal() as session:
        failure = session.get(IngestionFailure, failure_id)
        if failure is None:
            raise HTTPException(status_code=404, detail="Failure not found")
        if failure.resolved_at is None:
            failure.resolved_at = datetime.now(timezone.utc)
            session.commit()
        return {"failure_id": failure_id, "status": "resolved"}


@app.post("/pipeline/trigger", status_code=202, tags=["Pipeline"])
def trigger_pipeline(
    document_id: int = Query(...),
    version_id: int = Query(...),
    request: Request = None,
):
    """Manually enqueue the end-to-end compliance pipeline for a DocumentVersion."""
    tenant_id = getattr(request.state, "tenant_id", "default") if request else "default"
    task = celery_app.send_task(
        "app.tasks.run_compliance_pipeline_task",
        args=[document_id, version_id, tenant_id],
    )
    return {"task_id": task.id, "document_id": document_id, "version_id": version_id, "status": "queued"}


@app.get("/pipeline/runs", tags=["Pipeline"])
def list_pipeline_runs(request: Request, limit: int = Query(default=20, ge=1, le=100)):
    """List recent end-to-end compliance pipeline executions."""
    tenant_id = request.state.tenant_id
    with SessionLocal() as session:
        runs = session.scalars(
            select(PipelineRunRecord)
            .where(PipelineRunRecord.tenant_id == tenant_id)
            .order_by(desc(PipelineRunRecord.created_at)).limit(limit)
        ).all()
        return {
            "runs": [
                {
                    "id": r.id,
                    "document_id": r.document_id,
                    "version_id": r.version_id,
                    "base_version_id": r.base_version_id,
                    "status": r.status,
                    "diff_job_id": r.diff_job_id,
                    "applicability_summary": r.applicability_summary,
                    "verification_id": r.verification_id,
                    "remediation_id": r.remediation_id,
                    "error_message": r.error_message,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                }
                for r in runs
            ]
        }
