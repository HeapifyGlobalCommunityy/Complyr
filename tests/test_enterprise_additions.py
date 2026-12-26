"""Comprehensive tests for Strategic Enterprise Additions (§8.1-8.6)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.assurance_portal.router import router as assurance_router
from app.assurance_portal.service import AssuranceGrantRequest, AssurancePortalService
from app.atlas.extensions import (
    ExtractedAtlasItem,
    route_extraction_confidence,
    verify_atlas_reviewer_roles,
)
from app.connectors.registry import (
    CONNECTOR_CATALOG,
    ConnectorRegistration,
    validate_connector_registration,
)
from app.market_standard.router import router as market_router
from app.market_standard.service import CohortSubmission, MarketStandardService
from app.shadow_run.service import ShadowRunComparison, evaluate_shadow_run
from app.sovereign.config import assert_egress_allowed, resolve_sovereign_policy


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


def test_atlas_extensions_reviewer_rbac_and_confidence_routing():
    assert verify_atlas_reviewer_roles(["COMPLIANCE_MANAGER"]) is True
    assert verify_atlas_reviewer_roles(["INTERNAL_AUDITOR"]) is False
    assert verify_atlas_reviewer_roles(["UNKNOWN"]) is False

    routed = route_extraction_confidence(
        [
            ExtractedAtlasItem(item_type="OBLIGATION", title="High", confidence=0.95, requires_human_review=False),
            ExtractedAtlasItem(item_type="CONTROL", title="Forced Review", confidence=0.99, requires_human_review=True),
            ExtractedAtlasItem(item_type="OWNER", title="Low", confidence=0.60, requires_human_review=False),
        ],
        threshold=0.85,
    )
    assert [x["title"] for x in routed["auto_draft"]] == ["High"]
    assert {x["title"] for x in routed["needs_review"]} == {"Forced Review", "Low"}


def test_market_standard_enforces_strict_k_anonymity():
    with pytest.raises(ValueError, match=">= 10"):
        MarketStandardService(min_k=5)

    svc = MarketStandardService(min_k=10)
    for i in range(9):
        svc.submit(f"nbfc-{i}", CohortSubmission(cohort="digital-lending", control_coverage_pct=80.0 + i, median_remediation_days=10, verified_evidence_pct=70))
    suppressed = svc.benchmark("digital-lending")
    assert suppressed.status == "SUPPRESSED_K_ANONYMITY"
    assert suppressed.participant_count is None
    assert suppressed.control_coverage_median is None

    # 10th distinct tenant unlocks publication; duplicate submission from same tenant stays 10.
    svc.submit("nbfc-9", CohortSubmission(cohort="digital-lending", control_coverage_pct=90.0, median_remediation_days=8, verified_evidence_pct=85))
    svc.submit("nbfc-9", CohortSubmission(cohort="digital-lending", control_coverage_pct=92.0, median_remediation_days=8, verified_evidence_pct=85))
    pub = svc.benchmark("digital-lending")
    assert pub.status == "PUBLISHED"
    assert pub.participant_count == 10
    assert pub.control_coverage_median is not None

    # Router smoke test
    client = _mount(market_router)
    assert client.get("/v1/market-standard/cohorts/digital-lending").status_code == 401
    assert client.get("/v1/market-standard/cohorts/digital-lending", headers={"X-Test-Tenant": "t1"}).status_code == 200


def test_assurance_portal_time_bound_scoped_and_revocable():
    svc = AssurancePortalService()
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    issued = svc.create_grant(
        "acme",
        AssuranceGrantRequest(
            viewer_email="auditor@big4.example",
            viewer_role="STATUTORY_AUDITOR",
            allowed_export_ids=["EXP-1"],
            ttl_hours=24,
            purpose="Annual RBI compliance audit",
        ),
        now=now,
    )
    assert issued.read_only is True
    assert svc.verify_token(issued.portal_token, export_id="EXP-1", now=now + timedelta(hours=1)) is not None
    assert svc.verify_token(issued.portal_token, export_id="EXP-2", now=now + timedelta(hours=1)) is None
    assert svc.verify_token(issued.portal_token, export_id="EXP-1", now=now + timedelta(hours=25)) is None

    # Cross-tenant cannot revoke
    assert svc.revoke_grant("other", issued.grant_id) is None
    assert svc.revoke_grant("acme", issued.grant_id).revoked is True
    assert svc.verify_token(issued.portal_token, export_id="EXP-1", now=now + timedelta(hours=1)) is None

    client = _mount(assurance_router)
    assert client.get("/v1/assurance/grants", headers={"X-Test-Tenant": "acme"}).status_code == 200


def test_sovereign_policy_blocks_external_egress_for_byoc_vpc_hybrid():
    for tier in ("byoc", "india_vpc", "hybrid"):
        pol = resolve_sovereign_policy(tier=tier, model_alias="llama3")
        assert pol.external_llm_egress_allowed is False
        assert pol.india_residency_required is True
        with pytest.raises(PermissionError):
            assert_egress_allowed(pol, target_is_external=True)
        assert_egress_allowed(pol, target_is_external=False)

    cloud = resolve_sovereign_policy(tier="cloud")
    assert cloud.external_llm_egress_allowed is True
    assert_egress_allowed(cloud, target_is_external=True)


def test_connectors_catalog_validates_allowlist_and_blocks_raw_secrets():
    expected = {
        "sharepoint", "google_drive", "aws_s3", "azure_blob", "excel_csv",
        "finnone", "lentra", "salesforce_fsc", "karza", "signzy", "perfios",
        "idfy", "jira", "servicenow", "zendesk", "databricks", "snowflake", "bigquery",
    }
    assert expected <= set(CONNECTOR_CATALOG.keys())

    spec = validate_connector_registration(
        ConnectorRegistration(connector_id="jira", endpoint_url="https://acme.atlassian.net", secret_ref="complyr/prod/jira")
    )
    assert spec.category == "ticketing"

    with pytest.raises(ValueError, match="not on the source allowlist"):
        validate_connector_registration(
            ConnectorRegistration(connector_id="jira", endpoint_url="https://evil.example.com", secret_ref="complyr/prod/jira")
        )
    with pytest.raises(ValueError, match="never a raw credential"):
        validate_connector_registration(
            ConnectorRegistration(connector_id="excel_csv", secret_ref="sk-1234567890")
        )


def test_shadow_run_scorecard_computation():
    card = evaluate_shadow_run(
        "acme",
        ShadowRunComparison(
            window_days=90,
            complyr_detected_ids=["C1", "C2", "C3", "C4"],
            manual_detected_ids=["C1", "C2", "C3"],
            complyr_avg_hours_to_detect=2.0,
            manual_avg_hours_to_detect=48.0,
            complyr_verified_citation_pct=96.0,
            estimated_hours_saved=120.0,
        ),
    )
    assert card.recall_vs_manual_pct == 100.0
    assert card.complyr_only_catches == ["C4"]
    assert card.manual_only_misses == []
    assert card.speedup_factor == 24.0
    assert card.recommendation == "READY_FOR_PRODUCTION_CUTOVER"
    assert len(card.scorecard_sha256) == 64
