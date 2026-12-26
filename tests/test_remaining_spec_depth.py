"""Tests for remaining spec depth: Market Standard clauses/opt-outs, Assurance sampling/exceptions & Console SPA."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.assurance_portal.router import router as assurance_router
from app.assurance_portal.service import AssurancePortalService
from app.market_standard.router import router as market_router
from app.market_standard.service import MarketStandardService


def _mount(router):
    app = FastAPI()
    app.state.market_standard_service = MarketStandardService()
    app.state.assurance_portal_service = AssurancePortalService()

    @app.middleware("http")
    async def inject(request: Request, call_next):
        tid = request.headers.get("X-Test-Tenant")
        if tid:
            request.state.tenant_id = tid
        return await call_next(request)

    app.include_router(router)
    return TestClient(app)


def test_market_standard_clauses_and_per_segment_opt_outs():
    client = _mount(market_router)
    h1 = {"X-Test-Tenant": "nbfc-a"}
    h2 = {"X-Test-Tenant": "nbfc-b"}

    clauses = client.get("/v1/market-standard/clauses", headers=h1).json()
    assert len(clauses) >= 3
    assert all(c["signal_type"] == "MARKET_PRACTICE" for c in clauses)
    assert all("not RBI approval" in c["disclaimer"] for c in clauses)

    assert client.put("/v1/market-standard/opt-outs", json={"segment": "gold_loan", "excluded": True}, headers=h1).json() == {
        "excluded_segments": ["gold_loan"]
    }
    # Tenant isolation
    assert client.get("/v1/market-standard/opt-outs", headers=h2).json() == {"excluded_segments": []}
    # Re-include
    assert client.put("/v1/market-standard/opt-outs", json={"segment": "gold_loan", "excluded": False}, headers=h1).json() == {
        "excluded_segments": []
    }


def test_assurance_portal_sampling_and_exception_review():
    client = _mount(assurance_router)
    h1 = {"X-Test-Tenant": "nbfc-a"}
    h2 = {"X-Test-Tenant": "nbfc-b"}

    # Reproducible sampling with SHA-256
    req = {"population_ids": ["CTL-1", "CTL-2", "CTL-3", "CTL-4", "CTL-5"], "sample_size": 2, "seed": "fy26"}
    s1 = client.post("/v1/assurance/samples", json=req, headers=h1).json()
    s2 = client.post("/v1/assurance/samples", json=req, headers=h1).json()
    assert s1["selected_ids"] == s2["selected_ids"]
    assert s1["sample_sha256"] == s2["sample_sha256"]
    assert len(s1["selected_ids"]) == 2
    assert client.get("/v1/assurance/samples", headers=h2).json() == {"samples": []}

    # Exception lifecycle + cross-tenant protection
    exc = client.post(
        "/v1/assurance/exceptions",
        json={"reference_id": "CTL-2", "severity": "HIGH", "summary": "Missing V-CIP geo-tag evidence", "raised_by": "auditor@firm.in"},
        headers=h1,
    ).json()
    assert exc["status"] == "OPEN"
    eid = exc["exception_id"]
    assert client.patch(f"/v1/assurance/exceptions/{eid}", json={"status": "CLOSED", "resolution_notes": "fixed"}, headers=h2).status_code == 404
    resolved = client.patch(f"/v1/assurance/exceptions/{eid}", json={"status": "REMEDIATED", "resolution_notes": "Evidence attached"}, headers=h1).json()
    assert resolved["status"] == "REMEDIATED"


def test_console_spa_scaffold_contains_required_views():
    root = Path(__file__).resolve().parents[1] / "console-spa"
    app_tsx = (root / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "SSO Login (OIDC)" in app_tsx
    assert "Prior Clause" in app_tsx and "Updated Clause" in app_tsx
    assert "8-Hop Canonical Obligation Graph" in app_tsx
    assert "MARKET_PRACTICE" in app_tsx
    assert "Assurance Portal" in app_tsx
    assert "innerHTML" not in app_tsx
