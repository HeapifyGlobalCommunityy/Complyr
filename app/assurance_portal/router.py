"""FastAPI router for Complyr Assurance Portal (/v1/assurance)."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .service import AssuranceGrant, AssuranceGrantRequest, AssurancePortalService, IssuedAssuranceGrant


class SampleCreateRequest(BaseModel):
    population_ids: list[str] = Field(..., min_length=1, max_length=5000)
    sample_size: int = Field(..., ge=1, le=500)
    seed: str = Field(default="audit-v1", min_length=1, max_length=64)


class ExceptionCreateRequest(BaseModel):
    reference_id: str = Field(..., min_length=1, max_length=128)
    severity: str = Field(..., min_length=3, max_length=16)
    summary: str = Field(..., min_length=5, max_length=1000)
    raised_by: str = Field(..., min_length=2, max_length=128)


class ExceptionResolveRequest(BaseModel):
    status: str = Field(..., min_length=4, max_length=32)
    resolution_notes: str = Field(..., min_length=3, max_length=1000)

router = APIRouter(prefix="/v1/assurance", tags=["Assurance Portal"])


def _tenant_id(request: Request) -> str:
    tid = getattr(request.state, "tenant_id", None)
    if not isinstance(tid, str) or not tid.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required")
    return tid.strip()


def _svc(request: Request):
    svc = getattr(request.app.state, "assurance_portal_service", None)
    if svc is None:
        from .pg_service import PostgresAssurancePortalService

        svc = PostgresAssurancePortalService()
        request.app.state.assurance_portal_service = svc
    return svc


@router.post("/grants", response_model=IssuedAssuranceGrant)
def create_grant(payload: AssuranceGrantRequest, request: Request):
    return _svc(request).create_grant(_tenant_id(request), payload)


@router.get("/grants", response_model=list[AssuranceGrant])
def list_grants(request: Request):
    return _svc(request).list_grants(_tenant_id(request))


@router.post("/grants/{grant_id}/revoke", response_model=AssuranceGrant)
def revoke_grant(grant_id: str, request: Request):
    revoked = _svc(request).revoke_grant(_tenant_id(request), grant_id)
    if revoked is None:
        raise HTTPException(status_code=404, detail=f"Grant '{grant_id}' not found")
    return revoked


@router.get("/grants/verify", response_model=AssuranceGrant)
def verify_grant(
    request: Request,
    x_assurance_token: str | None = Header(default=None, alias="X-Assurance-Token"),
    export_id: str | None = Query(default=None),
):
    caller_tenant = _tenant_id(request)
    token = (x_assurance_token or "").strip()
    if len(token) < 8:
        raise HTTPException(
            status_code=400,
            detail="Pass the assurance grant token in the X-Assurance-Token header (query tokens are disabled).",
        )
    verified = _svc(request).verify_token(token, export_id=export_id, tenant_id=caller_tenant)
    if verified is None or verified.tenant_id != caller_tenant:
        raise HTTPException(status_code=403, detail="Assurance grant invalid, expired, revoked, or out of scope")
    return verified


@router.post("/samples")
def create_sample(payload: SampleCreateRequest, request: Request):
    try:
        return _svc(request).create_sample(
            _tenant_id(request), payload.population_ids, sample_size=payload.sample_size, seed=payload.seed
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/samples")
def list_samples(request: Request):
    return {"samples": _svc(request).list_samples(_tenant_id(request))}


@router.post("/exceptions")
def create_exception(payload: ExceptionCreateRequest, request: Request):
    return _svc(request).log_exception(
        _tenant_id(request),
        reference_id=payload.reference_id,
        severity=payload.severity,
        summary=payload.summary,
        raised_by=payload.raised_by,
    )


@router.get("/exceptions")
def list_exceptions(request: Request):
    return {"exceptions": _svc(request).list_exceptions(_tenant_id(request))}


@router.patch("/exceptions/{exception_id}")
def resolve_exception(exception_id: str, payload: ExceptionResolveRequest, request: Request):
    try:
        rec = _svc(request).resolve_exception(
            _tenant_id(request), exception_id, status=payload.status, resolution_notes=payload.resolution_notes
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Exception '{exception_id}' not found")
    return rec
