"""FastAPI router exposing Regulator/Board PDF+ZIP Export Bundles (/v1/exports)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, select

from app.db import SessionLocal
from regulatory.orm_models import ExportBundleRecord

from .bundle import LocalExportStorage, create_export_bundle, verify_export_bundle

router = APIRouter(prefix="/v1/exports", tags=["Export Bundles"])


class ExportCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=300)
    export_type: Literal["regulator_pack", "board_pack", "audit_pack"] = "regulator_pack"
    redact_pii: bool = True


class ExportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    export_id: str
    tenant_id: str
    export_type: str
    title: str
    bundle_sha256: str
    size_bytes: int
    pii_redacted: bool
    requested_by: str | None
    manifest_json: dict[str, Any]
    created_at: datetime


def _tenant_id(request: Request) -> str:
    tid = getattr(request.state, "tenant_id", None)
    if not isinstance(tid, str) or not tid.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required")
    return tid.strip()


def _get_storage(request: Request) -> LocalExportStorage:
    return getattr(request.app.state, "export_storage", None) or LocalExportStorage()


def _get_session_factory(request: Request):
    return getattr(request.app.state, "export_session_factory", None) or SessionLocal


@router.post("", response_model=ExportResponse, status_code=201)
def create_export_endpoint(payload: ExportCreateRequest, request: Request):
    tenant_id = _tenant_id(request)
    actor = getattr(request.state, "api_key_id", None)
    rec = create_export_bundle(
        session_factory=_get_session_factory(request),
        storage=_get_storage(request),
        tenant_id=tenant_id,
        title=payload.title,
        export_type=payload.export_type,
        requested_by=actor,
        redact_pii=payload.redact_pii,
    )
    return ExportResponse.model_validate(rec)


@router.get("", response_model=list[ExportResponse])
def list_exports_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    sf = _get_session_factory(request)
    with sf() as session:
        rows = session.scalars(
            select(ExportBundleRecord)
            .where(ExportBundleRecord.tenant_id == tenant_id)
            .order_by(desc(ExportBundleRecord.created_at))
        ).all()
        return [ExportResponse.model_validate(r) for r in rows]


@router.get("/{export_id}", response_model=ExportResponse)
def get_export_endpoint(export_id: str, request: Request):
    tenant_id = _tenant_id(request)
    sf = _get_session_factory(request)
    with sf() as session:
        rec = session.get(ExportBundleRecord, export_id)
        if rec is None or rec.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail=f"Export '{export_id}' not found")
        return ExportResponse.model_validate(rec)


@router.get("/{export_id}/verify")
def verify_export_endpoint(export_id: str, request: Request):
    tenant_id = _tenant_id(request)
    sf = _get_session_factory(request)
    with sf() as session:
        rec = session.get(ExportBundleRecord, export_id)
        if rec is None or rec.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail=f"Export '{export_id}' not found")
        return verify_export_bundle(rec, _get_storage(request))


@router.get("/{export_id}/download")
def download_export_endpoint(export_id: str, request: Request):
    tenant_id = _tenant_id(request)
    sf = _get_session_factory(request)
    with sf() as session:
        rec = session.get(ExportBundleRecord, export_id)
        if rec is None or rec.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail=f"Export '{export_id}' not found")
        try:
            data = _get_storage(request).get(rec.object_key, expected_sha256=rec.bundle_sha256)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{rec.export_id}.zip"'},
        )
