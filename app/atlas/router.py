"""Atlas upload and batch-validation API, protected by existing graph scopes."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .parsers import MAX_BYTES
from .service import AtlasService

router = APIRouter(prefix="/v1/atlas", tags=["Atlas Intake"])
SOURCE_KINDS = Literal["risk_register", "sop", "policy", "vendor_contract", "los_export", "lms_export",
                       "product_document", "consent_screen", "system_screenshot"]


class MappingDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mapping_id: str = Field(min_length=1, max_length=80)
    decision: Literal["APPROVED", "REJECTED"]
    corrections: dict[str, str] = Field(default_factory=dict)

    @field_validator("corrections")
    @classmethod
    def validate_corrections(cls, fields):
        allowed = {"title", "description", "owner", "system", "risk", "product", "journey", "vendor",
                   "policy", "data_elements", "exceptions", "evidence"}
        if set(fields) - allowed or any(len(value) > 4000 for value in fields.values()):
            raise ValueError("Unknown correction fields or values longer than 4,000 characters")
        return fields


class BatchReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_human_review: Literal[True]
    reviewer_name: str = Field(min_length=1, max_length=200)
    comments: str = Field(default="", max_length=2000)
    decisions: list[MappingDecision] = Field(min_length=1, max_length=100)


def _context(request, *, write=False):
    tenant = getattr(request.state, "tenant_id", None)
    if not isinstance(tenant, str) or not tenant.strip() or tenant == "__canonical__":
        raise HTTPException(401, "Authenticated tenant context required")
    scopes = set(getattr(request.state, "scopes", ()) or ())
    if ("graph:write" if write else "graph:read") not in scopes:
        raise HTTPException(403, "Atlas requires the corresponding graph scope")
    return tenant, getattr(request.state, "api_key_id", None)


def _service(request):
    return getattr(request.app.state, "atlas_service", None) or AtlasService()


@router.post("/imports", status_code=202)
async def upload(request: Request, filename: str = Query(min_length=1, max_length=200),
                 source_kind: SOURCE_KINDS = Query()):
    """Send raw file bytes, not multipart or a remote URL; parsing runs in Celery."""
    tenant, _ = _context(request, write=True)
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Atlas uploads are limited to 10 MiB")
        content.extend(chunk)
    try:
        return _service(request).submit(tenant, filename, source_kind, bytes(content))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/imports")
def list_imports(request: Request, limit: int = Query(50, ge=1, le=100)):
    tenant, _ = _context(request)
    return {"imports": _service(request).imports(tenant, limit)}


@router.get("/imports/{import_id}")
def get_import(import_id: str, request: Request):
    tenant, _ = _context(request)
    try:
        return _service(request).get_import(tenant, import_id)
    except KeyError as exc:
        raise HTTPException(404, "Atlas import not found") from exc


@router.get("/imports/{import_id}/mappings")
def get_mappings(import_id: str, request: Request, limit: int = Query(100, ge=1, le=500),
                 offset: int = Query(0, ge=0)):
    tenant, _ = _context(request)
    try:
        return {"mappings": _service(request).mappings(tenant, import_id, limit=limit, offset=offset)}
    except KeyError as exc:
        raise HTTPException(404, "Atlas import not found") from exc


@router.post("/imports/{import_id}/retry")
def retry_import(import_id: str, request: Request):
    tenant, actor = _context(request, write=True)
    try:
        return _service(request).retry_import(tenant, import_id, actor_id=actor)
    except KeyError as exc:
        raise HTTPException(404, "Atlas import not found") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/imports/{import_id}/review")
def review(import_id: str, body: BatchReview, request: Request):
    tenant, actor = _context(request, write=True)
    if not actor:
        raise HTTPException(401, "Authenticated API-key identity required")
    try:
        return {"decisions": _service(request).review(tenant, import_id,
            [d.model_dump() for d in body.decisions], actor_id=actor, reviewer_name=body.reviewer_name,
            comments=body.comments, confirmed=body.confirm_human_review)}
    except KeyError as exc:
        raise HTTPException(404, "Atlas mapping not found") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/imports/{import_id}/graph")
def approved_graph(import_id: str, request: Request, limit: int = Query(500, ge=1, le=500),
                   offset: int = Query(0, ge=0)):
    tenant, _ = _context(request)
    try:
        return _service(request).approved_graph(tenant, import_id, limit=limit, offset=offset)
    except KeyError as exc:
        raise HTTPException(404, "Atlas import not found") from exc


@router.post("/imports/{import_id}/evidence-pack")
def evidence_pack(import_id: str, request: Request):
    tenant, _ = _context(request, write=True)
    try:
        return _service(request).evidence_pack(tenant, import_id)
    except KeyError as exc:
        raise HTTPException(404, "Atlas import not found") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/imports/{import_id}/evidence-packs/{pack_id}/verify")
def verify_evidence_pack(import_id: str, pack_id: str, request: Request):
    tenant, _ = _context(request)
    try:
        return _service(request).verify_evidence_pack(tenant, import_id, pack_id)
    except KeyError as exc:
        raise HTTPException(404, "Atlas evidence pack not found") from exc
