"""Phase 5 tests: KYC, V-CIP, AML, Sanctions, Drift Detection & Case Files."""
from __future__ import annotations

from datetime import date

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.kyc.router import router as kyc_router
from app.kyc.service import SanctionsMatch


class FakeSanctionsProvider:
    def screen(self, query_name: str, *, min_score: float = 0.75) -> list[SanctionsMatch]:
        if "sanctioned" in query_name.lower():
            return [SanctionsMatch(entity_id="OS-99", matched_name=query_name, dataset="ofac", score=0.92)]
        return []


def _client():
    app = FastAPI()
    app.state.sanctions_provider = FakeSanctionsProvider()

    @app.middleware("http")
    async def inject(request: Request, call_next):
        tid = request.headers.get("X-Test-Tenant")
        if tid:
            request.state.tenant_id = tid
        return await call_next(request)

    app.include_router(kyc_router)
    return TestClient(app)


def test_vcip_periodic_review_aml_sanctions_drift_and_case_file():
    client = _client()
    assert client.get("/v1/kyc/aml/scenarios").status_code == 401
    h = {"X-Test-Tenant": "acme"}

    # V-CIP compliant vs missing controls
    ok = client.post(
        "/v1/kyc/vcip/check",
        headers=h,
        json={
            "journey_id": "J1", "secure_infrastructure": True, "geo_tagging_present": True,
            "timestamp_present": True, "liveness_check_passed": True, "spoof_detection_enabled": True,
            "face_match_passed": True, "concurrent_audit_enabled": True, "forged_identity_workflow_enabled": True,
        },
    )
    assert ok.status_code == 200 and ok.json()["status"] == "COMPLIANT"

    bad = client.post(
        "/v1/kyc/vcip/check",
        headers=h,
        json={
            "journey_id": "J2", "secure_infrastructure": True, "geo_tagging_present": False,
            "timestamp_present": True, "liveness_check_passed": False, "spoof_detection_enabled": True,
            "face_match_passed": True, "concurrent_audit_enabled": True, "forged_identity_workflow_enabled": True,
        },
    )
    assert bad.json()["status"] == "NON_COMPLIANT"
    assert bad.json()["human_review_required"] is True
    assert set(bad.json()["missing_controls"]) == {"geo_tagging_present", "liveness_check_passed"}

    # Periodic review escalation & leap-year boundary
    pr = client.post(
        "/v1/kyc/periodic-review",
        headers=h,
        json={
            "subject_ref": "tok_1", "previous_tier": "LOW", "current_tier": "HIGH",
            "last_kyc_date": "2024-02-29", "as_of_date": "2026-03-01",
        },
    )
    assert pr.json()["tier_escalated"] is True
    assert pr.json()["next_review_due"] == "2026-02-28"
    assert pr.json()["overdue"] is True

    # AML scenario library
    scenarios = client.get("/v1/kyc/aml/scenarios", headers=h)
    assert scenarios.status_code == 200 and len(scenarios.json()) >= 4

    # Sanctions: hit requires human review unless rationale + reviewer documented
    hit = client.post(
        "/v1/kyc/sanctions/screen",
        headers=h,
        json={"subject_ref": "tok_2", "query_name": "Sanctioned Entity"},
    )
    assert hit.json()["verdict"] == "POTENTIAL_MATCH"
    assert hit.json()["human_review_required"] is True

    fp = client.post(
        "/v1/kyc/sanctions/screen",
        headers=h,
        json={
            "subject_ref": "tok_2", "query_name": "Sanctioned Entity",
            "false_positive_rationale": "Different DOB and nationality", "reviewer_id": "usr_po_1",
        },
    )
    assert fp.json()["verdict"] == "FALSE_POSITIVE_DOCUMENTED"
    assert fp.json()["human_review_required"] is False

    # Drift detection
    drift = client.post(
        "/v1/kyc/drift/check",
        headers=h,
        json={"journey_id": "J1", "approved_controls": ["liveness", "geo_tag"], "active_controls": ["liveness", "legacy_bypass"]},
    )
    assert drift.json()["drift_detected"] is True
    assert drift.json()["missing_controls"] == ["geo_tag"]
    assert drift.json()["added_unapproved_controls"] == ["legacy_bypass"]

    # Case file SHA-256
    case = client.post(
        "/v1/kyc/case-files",
        headers=h,
        json={
            "subject_ref": "tok_2", "risk_tier": "HIGH",
            "documents": ["kyc_v1"], "screening_ids": [hit.json()["screening_id"]],
            "reviewer_id": "usr_po_1", "rule_citations": ["rbi:kyc:md#vcip"],
        },
    )
    assert case.status_code == 201 and len(case.json()["case_sha256"]) == 64
