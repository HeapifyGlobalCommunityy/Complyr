from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from .service import OrchestrationService

router = APIRouter(prefix="/v1/orchestration", tags=["orchestration"])
service = OrchestrationService()


class StartRegulatory(BaseModel):
    document: dict
    previous_document: dict | None = None


class StartAssessment(BaseModel):
    tenant_id: str
    event: dict
    profile: dict
    regulation: dict


class ResumeRequest(BaseModel):
    decision: str
    reviewer_id: str
    reviewer_role: str
    comments: str = ""


def actor(authorization: str = Header(...), x_tenant_id: str | None = Header(None)):
    if not authorization.startswith("Bearer ") or len(authorization) < 12:
        raise HTTPException(401, "authenticated bearer token required")
    return x_tenant_id


@router.post("/regulatory")
def start_regulatory(body: StartRegulatory, _: str | None = Depends(actor)):
    return service.start_regulatory(body.document, body.previous_document)


@router.post("/assessments")
def start_assessment(body: StartAssessment, tenant: str | None = Depends(actor)):
    if tenant != body.tenant_id: raise HTTPException(403, "tenant boundary mismatch")
    return service.start_assessment(body.tenant_id, body.event, body.profile, body.regulation)


@router.get("/reviews/pending")
def pending_reviews(tenant: str | None = Depends(actor)):
    return {"reviews": service.pending_reviews(tenant)}


@router.get("/runs/{workflow_id}")
def status(workflow_id: str, tenant: str | None = Depends(actor)):
    value = service.status(workflow_id, tenant)
    if not value: raise HTTPException(404, "run not found")
    return value


@router.get("/runs/{workflow_id}/history")
def history(workflow_id: str, tenant: str | None = Depends(actor)):
    return service.history(workflow_id, tenant)


@router.post("/runs/{workflow_id}/resume")
def resume(workflow_id: str, body: ResumeRequest, tenant: str | None = Depends(actor)):
    try:
        return service.resume(workflow_id, {**body.model_dump(), "authenticated": True}, tenant)
    except (KeyError, PermissionError) as exc: raise HTTPException(403, str(exc))
    except ValueError as exc: raise HTTPException(409, str(exc))
