from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response

from compliance.models import AssessmentStatus, ComplianceCheckRequest
from regulatory.job_manager import InMemoryJobManager
from regulatory.models import AuditEvent, JobType
from regulatory.repositories import InMemoryAssessmentRepo, InMemoryAuditRepo

router = APIRouter(prefix="/v1/compliance", tags=["compliance"])


def _tenant(request: Request) -> str:
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(404, "Resource not found")
    return str(tenant_id)


def _resources(request: Request):
    state = request.app.state
    return state.compliance_service, state.assessment_repo, state.audit_repo, state.job_manager


def _record_read(audits: InMemoryAuditRepo, tenant_id: str, check_id: str) -> None:
    audits.append(AuditEvent(
        event_id=f"evt_{uuid.uuid4().hex[:12]}", tenant_id=tenant_id,
        event_type="compliance.check.read", resource_id=check_id,
    ))


def _response_example(example: dict) -> dict:
    return {"responses": {200: {"content": {"application/json": {"example": example}}}}}


def _check_openapi_docs() -> dict:
    request_example = {"product": "personal_loan_dla", "journey": "onboarding", "vendor": "lsp_abc",
                       "data_elements": ["aadhaar", "pan"], "customer_type": "retail",
                       "nbfc_layer": "middle_layer"}
    response_example = {"check_id": "check_123", "status": "PENDING_REVIEW", "confidence": 0.0,
                        "impacted_obligations": [], "recommended_controls": [],
                        "evidence_status": "UNKNOWN", "human_review_required": True,
                        "verification": {"verdict": "needs_human", "action": "escalate",
                            "confidence": 0.0, "citation_coverage": 0.0, "failed_checks": [],
                            "human_review_required": True, "created_at": "2026-12-11T10:00:00Z",
                            "sha256": "<sha256>"}}
    return {
        "requestBody": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/ComplianceCheckRequest"},
            "example": request_example,
        }}},
        "responses": {
            200: {"content": {"application/json": {"example": response_example}}},
            202: {"content": {"application/json": {"example": {"job_id": "job_456", "status": "queued"}}}},
        },
    }


@router.post("/check", openapi_extra=_check_openapi_docs())
async def create_check(body: ComplianceCheckRequest, request: Request,
                       response: Response,
                       async_: bool = Query(False, alias="async")):
    tenant_id = _tenant(request)
    service, _, _, jobs = _resources(request)
    sync = getattr(request.app.state.ingestion_service, "sync_crawler_documents", None)
    if sync:
        sync(tenant_id)
    if not async_:
        result = await service.check(tenant_id, body)
        return result.model_dump(mode="json")

    async def execute(job):
        job.current_stage = "assessment"
        job.progress = {"assessment": 25, "verification": 0, "persistence": 0}
        result = await service.check(tenant_id, body)
        job.current_stage = "verification"
        job.progress = {"assessment": 100, "verification": 100, "persistence": 100}
        return result.check_id

    job = await jobs.submit(tenant_id, JobType.compliance_check, execute)
    response.status_code = 202
    return {"job_id": job.job_id, "status": "queued"}


@router.get("/checks/{check_id}/verification", openapi_extra=_response_example({
    "verdict": "verified", "action": "pass", "confidence": 1.0, "citation_coverage": 1.0,
    "claims": [], "citations": [], "failed_checks": [], "human_review_required": False,
    "created_at": "2026-12-11T10:00:00Z", "sha256": "<sha256>",
}))
async def get_verification(check_id: str, request: Request):
    tenant_id = _tenant(request)
    _, assessments, audits, _ = _resources(request)
    result = assessments.get(tenant_id, check_id)
    if result is None:
        raise HTTPException(404, "Resource not found")
    _record_read(audits, tenant_id, check_id)
    return result["verification"]


@router.get("/checks/{check_id}", openapi_extra=_response_example({
    "check_id": "check_123", "status": "AT_RISK", "confidence": 1.0,
    "impacted_obligations": [], "recommended_controls": [], "evidence_status": "MISSING",
    "human_review_required": False, "verification": {},
}))
async def get_check(check_id: str, request: Request):
    tenant_id = _tenant(request)
    _, assessments, audits, _ = _resources(request)
    result = assessments.get(tenant_id, check_id)
    if result is None:
        raise HTTPException(404, "Resource not found")
    _record_read(audits, tenant_id, check_id)
    return result


@router.get("/checks", openapi_extra=_response_example({"items": [], "page": 1, "page_size": 20, "total": 0}))
async def list_checks(request: Request, status: AssessmentStatus | None = None,
                      product: str | None = None, journey: str | None = None,
                      vendor: str | None = None, date_from: date | None = None,
                      date_to: date | None = None, human_review_required: bool | None = None,
                      page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    tenant_id = _tenant(request)
    _, assessments, audits, _ = _resources(request)
    results = assessments.list(tenant_id)
    if status:
        results = [item for item in results if item.get("status") == status.value]
    if product:
        results = [item for item in results if item.get("product") == product]
    if journey:
        results = [item for item in results if item.get("journey") == journey]
    if vendor:
        results = [item for item in results if item.get("vendor") == vendor]
    if human_review_required is not None:
        results = [item for item in results if item.get("human_review_required") is human_review_required]
    if date_from:
        results = [item for item in results if date.fromisoformat(item["created_at"][:10]) >= date_from]
    if date_to:
        results = [item for item in results if date.fromisoformat(item["created_at"][:10]) <= date_to]
    results.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    total = len(results)
    start = (page - 1) * page_size
    audits.append(AuditEvent(
        event_id=f"evt_{uuid.uuid4().hex[:12]}", tenant_id=tenant_id,
        event_type="compliance.check.listed", payload={"count": len(results)},
    ))
    return {"items": results[start:start + page_size], "page": page,
            "page_size": page_size, "total": total}
