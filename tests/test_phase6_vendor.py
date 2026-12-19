"""Phase 6 tests: Continuous Vendor Risk scoring, alerts & tenant isolation."""
from __future__ import annotations

import sys
import types
from datetime import date

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool


def _setup():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SF = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    if "app.db" not in sys.modules:
        try:
            import app.db  # noqa: F401
        except ModuleNotFoundError:
            class _Base(DeclarativeBase):
                pass
            stub = types.ModuleType("app.db")
            stub.Base = _Base
            stub.engine = engine
            stub.SessionLocal = SF
            stub.init_db = lambda: None
            sys.modules["app.db"] = stub

    from app.obligation_graph import models as og_models
    from app.vendor import router as v_router, service as v_service

    og_models.Base.metadata.create_all(bind=engine, tables=[og_models.FabricVendor.__table__, og_models.FabricDataFlow.__table__])
    return og_models, v_router, v_service, SF


OG, V_ROUTER, V_SERVICE, SF = _setup()


def test_vendor_risk_scoring_alerts_and_tenant_isolation():
    with SF() as session:
        v_good = OG.FabricVendor(
            vendor_id="VND-OK", tenant_id="acme", vendor_key="lsp-ok", name="Good LSP",
            vendor_type="LSP", risk_tier="LOW",
            data_localization_status="INDIA_VERIFIED", attestation_status="VERIFIED",
            metadata_json={"attestation_expires_at": "2030-01-01"},
        )
        v_bad = OG.FabricVendor(
            vendor_id="VND-BAD", tenant_id="acme", vendor_key="kyc-bad", name="Risky KYC",
            vendor_type="KYC", risk_tier="HIGH",
            data_localization_status="UNKNOWN", attestation_status="PENDING",
            metadata_json={"attestation_expires_at": "2020-01-01"},
        )
        f_ok = OG.FabricDataFlow(
            flow_id="FLW-OK", tenant_id="acme", source_system="LOS", destination_system="Good LSP",
            vendor_id="VND-OK", data_elements=["pan"], residency_region="ap-south-1", encrypted=True,
        )
        f_bad = OG.FabricDataFlow(
            flow_id="FLW-BAD", tenant_id="acme", source_system="LOS", destination_system="Risky KYC",
            vendor_id="VND-BAD", data_elements=["aadhaar"], residency_region="us-east-1", encrypted=False,
        )
        session.add_all([v_good, v_bad, f_ok, f_bad])
        session.commit()

    app = FastAPI()
    app.state.vendor_session_factory = SF

    @app.middleware("http")
    async def inject(request: Request, call_next):
        tid = request.headers.get("X-Test-Tenant")
        if tid:
            request.state.tenant_id = tid
        return await call_next(request)

    app.include_router(V_ROUTER.router)
    client = TestClient(app)

    assert client.get("/v1/vendors").status_code == 401
    h = {"X-Test-Tenant": "acme"}

    ok_rep = client.get("/v1/vendors/VND-OK/risk", headers=h).json()
    assert ok_rep["risk_band"] == "LOW" and ok_rep["human_review_required"] is False
    assert ok_rep["findings"] == []

    bad_rep = client.get("/v1/vendors/VND-BAD/risk", headers=h).json()
    assert bad_rep["risk_band"] == "CRITICAL" and bad_rep["risk_score"] == 100
    assert bad_rep["human_review_required"] is True
    codes = {f["code"] for f in bad_rep["findings"]}
    assert {
        "MISSING_INDIA_LOCALIZATION", "PENDING_ATTESTATION", "EXPIRED_ATTESTATION",
        "NON_INDIA_DATA_FLOW", "UNENCRYPTED_DATA_FLOW",
    } <= codes

    # Alerts return only HIGH/CRITICAL vendors
    alerts = client.get("/v1/vendors/alerts", headers=h).json()
    assert [a["vendor_id"] for a in alerts] == ["VND-BAD"]

    # Cross-tenant cannot see VND-BAD
    assert client.get("/v1/vendors/VND-BAD/risk", headers={"X-Test-Tenant": "other"}).status_code == 404
