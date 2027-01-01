from datetime import datetime, timezone

import httpx
from app.celery_app import celery_app
from app.config import RBI_SOURCES, settings
from app.crawler import Candidate, crawl_rbi, discover_listing, discover_rss, pdf_links, process_candidate
from app.db import SessionLocal
from app.models import IngestionFailure


@celery_app.task(name="app.tasks.run_atlas_intake_task", soft_time_limit=540, time_limit=600)
def run_atlas_intake_task():
    from app.atlas.service import AtlasService

    processed = AtlasService().process_one()
    if processed:
        celery_app.send_task("app.tasks.run_atlas_intake_task")
    return {"processed": processed}


@celery_app.task(name="app.tasks.recover_orchestration_task", soft_time_limit=540, time_limit=600)
def recover_orchestration_task():
    from orchestration.service import OrchestrationService

    service = OrchestrationService()
    try:
        return {"recovered": service.recover_pending(limit=1)}
    finally:
        service.close()


@celery_app.task(name="app.tasks.run_regulatory_workflow_task", soft_time_limit=540, time_limit=600)
def run_regulatory_workflow_task(workflow_id: str):
    """Wake a committed global Graph A request; existing Beat recovery is the backstop."""
    from orchestration.service import OrchestrationService

    service = OrchestrationService()
    try:
        run = service.status(workflow_id, "")
        if not run or run["graph"] != "regulatory":
            raise ValueError("Global regulatory workflow not found")
        service.execute_background(workflow_id, "")
        current = service.status(workflow_id, "")
        return {"workflow_id": workflow_id, "status": current["status"]}
    finally:
        service.close()


@celery_app.task(name="app.tasks.run_background_check_task")
def run_background_check_task():
    """Drain one durable request; Beat also wakes jobs missed during outages."""
    import asyncio
    from compliance.service import build_production_service
    from regulatory.job_manager import PostgresJobManager

    processed = asyncio.run(PostgresJobManager().run_one(build_production_service()))
    if processed:
        celery_app.send_task("app.tasks.run_background_check_task")
    return {"processed": processed}


@celery_app.task(name="app.tasks.crawl_rbi_task", autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={"max_retries": 3})
def crawl_rbi_task():
    return crawl_rbi()


@celery_app.task(name="app.tasks.run_compliance_pipeline_task", autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={"max_retries": 2})
def run_compliance_pipeline_task(document_id: int, version_id: int, tenant_id: str = "default"):
    from app.pipeline import run_compliance_pipeline

    return run_compliance_pipeline(document_id=document_id, version_id=version_id, tenant_id=tenant_id)


@celery_app.task(name="app.tasks.retry_failure_task")
def retry_failure_task(failure_id: int):
    with SessionLocal() as session:
        failure = session.get(IngestionFailure, failure_id)
        if failure is None or failure.resolved_at is not None:
            return {"failure_id": failure_id, "status": "not_retryable"}
        url, source_name = failure.source_url, failure.source_name

    try:
        with httpx.Client(
            timeout=httpx.Timeout(45, connect=15),
            headers={"User-Agent": settings.user_agent},
            follow_redirects=True,
        ) as client:
            source_type = next((kind for name, source_url, kind in RBI_SOURCES
                                if name == source_name and source_url == url), None)
            if source_type == "rss":
                candidates = discover_rss(client, source_name, url, settings.max_documents_per_run)
            elif source_type == "listing":
                candidates = discover_listing(client, source_name, url, settings.max_documents_per_run)
            else:
                candidates = pdf_links(client, url, "RBI regulatory document", source_name, url)
                if not candidates and url.lower().split("?")[0].endswith(".pdf"):
                    candidates = [Candidate(url=url, title="RBI regulatory document", source_name=source_name, listing_url=url)]
            if not candidates:
                raise ValueError("Retry found no PDF candidates at the failed RBI source")
            results = [process_candidate(candidate, client) for candidate in candidates]
        with SessionLocal() as session:
            failure = session.get(IngestionFailure, failure_id)
            if failure:
                failure.resolved_at = datetime.now(timezone.utc)
                session.commit()
        return {"failure_id": failure_id, "status": "resolved", "results": results}
    except Exception as exc:
        with SessionLocal() as session:
            failure = session.get(IngestionFailure, failure_id)
            if failure:
                failure.error = str(exc)[:4000]
                session.commit()
        return {"failure_id": failure_id, "status": "failed", "error": str(exc)}
