"""FastAPI router for Continuous Vendor Risk (/v1/vendors)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from app.db import SessionLocal, tenant_session
from app.obligation_graph.models import FabricDataFlow, FabricVendor

from .service import VendorRiskReport, assess_vendor_risk

router = APIRouter(prefix="/v1/vendors", tags=["Continuous Vendor Risk"])


def _tenant_id(request: Request) -> str:
    tid = getattr(request.state, "tenant_id", None)
    if not isinstance(tid, str) or not tid.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required")
    return tid.strip()


def _sf(request: Request):
    return getattr(request.app.state, "vendor_session_factory", None) or SessionLocal


@router.get("", response_model=list[VendorRiskReport])
def list_vendor_risk_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=_sf(request)) as session:
        vendors = session.scalars(select(FabricVendor).where(FabricVendor.tenant_id == tenant_id)).all()
        reports = []
        for vendor in vendors:
            flows = list(
                session.scalars(
                    select(FabricDataFlow).where(
                        FabricDataFlow.tenant_id == tenant_id,
                        FabricDataFlow.vendor_id == vendor.vendor_id,
                    )
                ).all()
            )
            reports.append(assess_vendor_risk(vendor, flows))
        return reports


@router.get("/alerts", response_model=list[VendorRiskReport])
def list_vendor_alerts_endpoint(request: Request):
    reports = list_vendor_risk_endpoint(request)
    return [r for r in reports if r.human_review_required]


@router.get("/{vendor_id}/risk", response_model=VendorRiskReport)
def get_vendor_risk_endpoint(vendor_id: str, request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=_sf(request)) as session:
        vendor = session.scalar(
            select(FabricVendor).where(
                FabricVendor.vendor_id == vendor_id,
                FabricVendor.tenant_id == tenant_id,
            )
        )
        if vendor is None:
            raise HTTPException(status_code=404, detail=f"Vendor '{vendor_id}' not found")
        flows = list(
            session.scalars(
                select(FabricDataFlow).where(
                    FabricDataFlow.tenant_id == tenant_id,
                    FabricDataFlow.vendor_id == vendor.vendor_id,
                )
            ).all()
        )
        return assess_vendor_risk(vendor, flows)
