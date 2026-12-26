"""Tests verifying persistent SQLAlchemy services for Market Standard & Assurance Portal."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.assurance_portal.orm_models import (
    AssuranceExceptionRecord,
    AssuranceGrantRecord,
    AssuranceSampleRecord,
)
from app.assurance_portal.pg_service import PostgresAssurancePortalService
from app.assurance_portal.service import AssuranceGrantRequest
from app.market_standard.orm_models import (
    MarketStandardOptOutRecord,
    MarketStandardSubmissionRecord,
)
from app.market_standard.pg_service import PostgresMarketStandardService
from app.market_standard.service import CohortSubmission


def _make_sf():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for tbl in (
        MarketStandardSubmissionRecord.__table__,
        MarketStandardOptOutRecord.__table__,
        AssuranceGrantRecord.__table__,
        AssuranceSampleRecord.__table__,
        AssuranceExceptionRecord.__table__,
    ):
        tbl.create(bind=engine, checkfirst=True)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def test_postgres_market_standard_persists_across_service_recreation():
    sf = _make_sf()
    s1 = PostgresMarketStandardService(session_factory=sf, min_k=10)
    for i in range(10):
        s1.submit(
            f"nbfc-{i}",
            CohortSubmission(
                cohort="digital-lending",
                control_coverage_pct=80.0 + i,
                median_remediation_days=12.0,
                verified_evidence_pct=75.0,
            ),
        )
    s1.set_segment_opt_out("nbfc-0", "gold_loan", excluded=True)

    # Fresh service instance simulates process restart / second replica
    s2 = PostgresMarketStandardService(session_factory=sf, min_k=10)
    bench = s2.benchmark("digital-lending")
    assert bench.status == "PUBLISHED" and bench.participant_count == 10
    assert s2.get_opt_outs("nbfc-0") == ["gold_loan"]
    assert s2.get_opt_outs("nbfc-1") == []


def test_postgres_assurance_portal_persists_grants_samples_and_exceptions():
    sf = _make_sf()
    now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    a1 = PostgresAssurancePortalService(session_factory=sf)
    issued = a1.create_grant(
        "acme",
        AssuranceGrantRequest(
            viewer_email="auditor@firm.in",
            viewer_role="STATUTORY_AUDITOR",
            allowed_export_ids=["EXP-1"],
            ttl_hours=48,
            purpose="Statutory audit FY26",
        ),
        now=now,
    )
    sample = a1.create_sample("acme", ["C1", "C2", "C3", "C4"], sample_size=2, seed="fy26")
    exc = a1.log_exception("acme", reference_id="C2", severity="HIGH", summary="Missing signoff", raised_by="auditor")

    # Fresh service instance verifies DB persistence
    a2 = PostgresAssurancePortalService(session_factory=sf)
    assert a2.verify_token(issued.portal_token, export_id="EXP-1", now=now + timedelta(hours=1)) is not None
    assert a2.verify_token(issued.portal_token, export_id="EXP-2", now=now + timedelta(hours=1)) is None
    assert a2.revoke_grant("other", issued.grant_id) is None
    assert a2.revoke_grant("acme", issued.grant_id).revoked is True
    assert a2.verify_token(issued.portal_token, export_id="EXP-1", now=now + timedelta(hours=1)) is None

    assert len(a2.list_samples("acme")) == 1
    assert a2.list_samples("acme")[0]["sample_sha256"] == sample["sample_sha256"]
    assert a2.resolve_exception("acme", exc["exception_id"], status="CLOSED", resolution_notes="Verified")["status"] == "CLOSED"
