from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from .service import OrchestrationService

router = APIRouter(prefix="/v1/orchestration", tags=["orchestration"])
service = OrchestrationService()


class DocumentIn(BaseModel):
    """Fields IngestionAdapter and publish_node require; other fields (semantic_changes, valid, ...) pass through."""
    model_config = ConfigDict(extra="allow")
    document_id: int | str
    version_id: int | str
    title: str
    content_hash: str
    artifact_ref: str


class ChangeEventIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    event_id: str  # used for the assessment idempotency key


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str  # must equal tenant_id (tenant boundary)


class StartRegulatory(BaseModel):
    document: DocumentIn
    previous_document: dict | None = None


class StartAssessment(BaseModel):
    tenant_id: str | None = None
    event: ChangeEventIn
    profile: ProfileIn
    regulation: dict  # validated by the Applicability agent's RegulatoryDocument model


class ResumeRequest(BaseModel):
    decision: str
    reviewer_id: str
    reviewer_role: str
    comments: str = ""


def actor(request: Request) -> str:
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(401, "authenticated tenant API key required")
    return tenant_id


@router.post("/regulatory")
def start_regulatory(body: StartRegulatory, _: str | None = Depends(actor)):
    return service.start_regulatory(body.document.model_dump(), body.previous_document)


@router.post("/assessments")
def start_assessment(body: StartAssessment, tenant: str | None = Depends(actor)):
    if body.tenant_id is not None and tenant != body.tenant_id:
        raise HTTPException(403, "tenant boundary mismatch")
    return service.start_assessment(tenant, body.event.model_dump(), body.profile.model_dump(), body.regulation)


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
