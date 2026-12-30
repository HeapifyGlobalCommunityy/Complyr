"""
Complyr Team 3: Automated Unit Test Suite (pytest)
Tests tasks T23, T24, T25, T26 against strict compliance assertions,
plus Phase 1 correctness, governance, and tenant-isolation tests.
"""

import hashlib
import json
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

# Guard SQLite/in-memory execution when psycopg / alembic are not installed on host Python.
try:
    import psycopg  # noqa: F401
except ImportError:
    os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

try:
    from alembic import command as _alembic_cmd  # noqa: F401
    from alembic.config import Config as _alembic_cfg  # noqa: F401
except ImportError:
    _alembic_stub = types.ModuleType("alembic")
    _alembic_stub.command = types.ModuleType("alembic.command")
    _alembic_stub.command.upgrade = lambda *a, **kw: None
    _alembic_stub.config = types.ModuleType("alembic.config")
    _alembic_stub.config.Config = object
    _alembic_stub.op = types.ModuleType("alembic.op")
    sys.modules["alembic"] = _alembic_stub
    sys.modules["alembic.command"] = _alembic_stub.command
    sys.modules["alembic.config"] = _alembic_stub.config
    sys.modules["alembic.op"] = _alembic_stub.op

try:
    from team3_remediation.schemas import (
        ActionStatus,
        EvidenceVerificationVerdict,
        ImpactAssessmentInput,
        RemediationAction,
        RemediationResolutionEvidence,
        ResolutionEvidenceInput,
        RiskSeverity,
        ReviewStatus,
        ReviewDecision,
    )
    from team3_remediation.remediation_agent import RemediationAgent
    from team3_remediation.human_review import HumanReviewAgent, ReviewDecision as HumanReviewDecision
    from team3_remediation.workflow_graph import RemediationGraphWorkflow, RemediationState
    from team3_remediation import api as remediation_api
    from team3_remediation import store as remediation_store
except ImportError:
    from schemas import (
        ActionStatus,
        EvidenceVerificationVerdict,
        ImpactAssessmentInput,
        RemediationAction,
        RemediationResolutionEvidence,
        ResolutionEvidenceInput,
        RiskSeverity,
        ReviewStatus,
        ReviewDecision,
    )
    from remediation_agent import RemediationAgent
    from human_review import HumanReviewAgent, ReviewDecision as HumanReviewDecision
    from workflow_graph import RemediationGraphWorkflow, RemediationState
    import api as remediation_api
    import store as remediation_store


@pytest.fixture
def agent():
    return RemediationAgent()


@pytest.fixture
def high_risk_gap():
    return ImpactAssessmentInput(
        impact_id="TEST-GAP-001",
        regulation_source="RBI Digital Lending Directions 2025",
        clause_id="Clause 4.2",
        clause_text="All borrower data must be localized in India.",
        citations=["rbi:dld:2025#clause-4.2"],
        nbfc_layer="middle_layer",
        impacted_product="personal_loan_dla",
        impacted_journey="onboarding",
        impacted_vendor="test_lsp_vendor",
        impacted_components=["lsp_agreement", "consent_screen"],
        gap_description="LSP stores borrower data outside India.",
        risk_severity=RiskSeverity.HIGH,
        compliance_deadline="2026-12-31",
        verification_confidence=0.95
    )


@pytest.fixture
def low_risk_gap():
    return ImpactAssessmentInput(
        impact_id="TEST-GAP-002",
        regulation_source="RBI Fair Practices Code",
        clause_id="Section 2.1",
        clause_text="Key Fact Statement font size must be legible.",
        citations=["rbi:fpc:2024#sec-2.1"],
        nbfc_layer="middle_layer",
        impacted_product="consumer_loan",
        impacted_journey="loan_agreement_display",
        gap_description="Font size of KFS disclosure is 9pt instead of 10pt.",
        risk_severity=RiskSeverity.LOW,
        compliance_deadline="2027-01-31",
        verification_confidence=0.90
    )


# -----------------------------------------------------------------------------
# TEST 1: Task T23 - Policy Redlines & Citations
# -----------------------------------------------------------------------------
def test_task_t23_policy_redlines_and_citations(agent, high_risk_gap):
    """Asserts that T23 generates legal redlines with verified RBI citations."""
    plan = agent.generate_remediation_plan(high_risk_gap)
    
    assert len(plan.policy_redlines) > 0, "Agent must generate at least 1 policy redline"
    redline = plan.policy_redlines[0]
    assert redline.proposed_clause_text != "", "Redline proposed text cannot be empty"
    assert "rbi:dld:2025#clause-4.2" in redline.citations, "Redline must carry exact RBI citation"
    assert len(plan.control_specifications) > 0, "Agent must generate control specifications"


# -----------------------------------------------------------------------------
# TEST 2: Task T24 - Jira Tickets & Acceptance Criteria
# -----------------------------------------------------------------------------
def test_task_t24_tickets_and_test_cases(agent, high_risk_gap):
    """Asserts that T24 creates Jira tickets with acceptance criteria and QA tests."""
    plan = agent.generate_remediation_plan(high_risk_gap)
    
    assert len(plan.tickets) > 0, "Agent must create at least 1 engineering ticket"
    ticket = plan.tickets[0]
    assert ticket.priority == RiskSeverity.HIGH, "Ticket priority must match risk severity"
    assert len(ticket.acceptance_criteria) >= 2, "Ticket must have multiple acceptance criteria"
    assert len(plan.test_cases) > 0, "Agent must generate compliance test cases"


# -----------------------------------------------------------------------------
# TEST 3: Task T25 - Vendor Questionnaire Inquiries
# -----------------------------------------------------------------------------
def test_task_t25_vendor_questionnaires(agent, high_risk_gap):
    """Asserts that T25 drafts vendor attestation inquiries if a vendor is impacted."""
    plan = agent.generate_remediation_plan(high_risk_gap)
    
    assert len(plan.vendor_items) > 0, "Agent must generate vendor questionnaire items"
    v_item = plan.vendor_items[0]
    assert v_item.vendor_target == "test_lsp_vendor"
    assert "India" in v_item.question_text


# -----------------------------------------------------------------------------
# TEST 4: Task T26 - Risk-Based Approver Routing
# -----------------------------------------------------------------------------
def test_task_t26_risk_routing_high_vs_low(agent, high_risk_gap, low_risk_gap):
    """Asserts that:
    - LOW: No approval required (Auto-approved immediately)
    - MEDIUM: Single approval required (COMPLIANCE_MANAGER)
    - HIGH: Triple-control approval required (CRO, GC, Head of Compliance)
    """
    # 1. HIGH RISK -> All 3 must approve
    high_plan = agent.generate_remediation_plan(high_risk_gap)
    assert high_plan.human_review_required is True
    assert high_plan.review_status == ReviewStatus.PENDING_APPROVAL
    assert set(high_plan.assigned_reviewers) == {"CHIEF_RISK_OFFICER", "GENERAL_COUNSEL", "HEAD_OF_COMPLIANCE"}

    # 2. MEDIUM RISK -> 1 person approval
    med_gap = low_risk_gap.model_copy()
    med_gap.risk_severity = RiskSeverity.MEDIUM
    med_plan = agent.generate_remediation_plan(med_gap)
    assert med_plan.human_review_required is True
    assert med_plan.review_status == ReviewStatus.PENDING_APPROVAL
    assert med_plan.assigned_reviewers == ["COMPLIANCE_MANAGER"]

    # 3. LOW RISK -> No approval needed, auto-approved
    low_plan = agent.generate_remediation_plan(low_risk_gap)
    assert low_plan.human_review_required is False
    assert low_plan.review_status == ReviewStatus.APPROVED
    assert len(low_plan.assigned_reviewers) == 0

    # 4. LOW CONFIDENCE (< 0.80) -> No approval permitted, blocked for manual verification
    unverified_gap = high_risk_gap.model_copy()
    unverified_gap.verification_confidence = 0.65
    unverified_plan = agent.generate_remediation_plan(unverified_gap)
    assert unverified_plan.review_status == ReviewStatus.BLOCKED_LOW_CONFIDENCE
    assert len(unverified_plan.assigned_reviewers) == 0


# -----------------------------------------------------------------------------
# TEST 5: Task T26 - Cryptographic Evidence Vault SHA-256 Hash
# -----------------------------------------------------------------------------
def test_evidence_vault_hash_is_valid_sha256(agent, high_risk_gap):
    """Asserts that every plan produces a valid 64-character SHA-256 hash."""
    plan = agent.generate_remediation_plan(high_risk_gap)
    
    assert plan.audit_hash is not None, "Audit hash must not be None"
    assert len(plan.audit_hash) == 64, "Audit hash must be a 64-character SHA-256 string"
    assert all(c in "0123456789abcdef" for c in plan.audit_hash), "Hash must be valid hexadecimal"


# -----------------------------------------------------------------------------
# TEST 6: Review state machine (who may decide, when, and how often)
# -----------------------------------------------------------------------------
try:
    from team3_remediation.human_review import ReviewStateError
except ImportError:
    from human_review import ReviewStateError


def _decide(agent, plan, role, decision):
    return agent.human_review_agent.record_decision(plan, f"Reviewer {role}", role, decision, "ok")


def test_decision_ids_are_unique_across_plans(agent, high_risk_gap):
    plan_a = agent.generate_remediation_plan(high_risk_gap)
    plan_b = agent.generate_remediation_plan(high_risk_gap)
    _decide(agent, plan_a, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    _decide(agent, plan_b, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    assert plan_a.review_decisions[0].decision_id != plan_b.review_decisions[0].decision_id


def test_only_reviewer_outcomes_are_accepted(agent, high_risk_gap):
    plan = agent.generate_remediation_plan(high_risk_gap)
    for invalid in (ReviewStatus.DISPATCHED, ReviewStatus.DRAFT, ReviewStatus.PENDING_APPROVAL):
        with pytest.raises(ValueError):
            _decide(agent, plan, "GENERAL_COUNSEL", invalid)
    assert plan.review_decisions == []


def test_same_role_cannot_sign_twice(agent, high_risk_gap):
    plan = agent.generate_remediation_plan(high_risk_gap)
    _decide(agent, plan, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    with pytest.raises(ReviewStateError):
        _decide(agent, plan, "GENERAL_COUNSEL", ReviewStatus.APPROVED)


def test_rejected_plan_cannot_be_approved_later(agent, high_risk_gap):
    plan = agent.generate_remediation_plan(high_risk_gap)
    _decide(agent, plan, "CHIEF_RISK_OFFICER", ReviewStatus.REJECTED)
    with pytest.raises(ReviewStateError):
        _decide(agent, plan, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    assert plan.review_status == ReviewStatus.REJECTED


def test_approved_plan_is_closed_to_further_decisions(agent, high_risk_gap):
    gap = high_risk_gap.model_copy()
    gap.risk_severity = RiskSeverity.MEDIUM
    plan = agent.generate_remediation_plan(gap)
    _decide(agent, plan, "COMPLIANCE_MANAGER", ReviewStatus.APPROVED)
    assert plan.review_status == ReviewStatus.APPROVED
    with pytest.raises(ReviewStateError):
        _decide(agent, plan, "COMPLIANCE_MANAGER", ReviewStatus.REJECTED)


def test_quorum_still_requires_all_three_executives(agent, high_risk_gap):
    plan = agent.generate_remediation_plan(high_risk_gap)
    _decide(agent, plan, "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED)
    _decide(agent, plan, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    assert plan.review_status == ReviewStatus.PENDING_APPROVAL
    _decide(agent, plan, "HEAD_OF_COMPLIANCE", ReviewStatus.APPROVED)
    assert plan.review_status == ReviewStatus.APPROVED


# -----------------------------------------------------------------------------
# PHASE 1 TESTS: Correctness, Governance, Timestamps, Tenant Isolation, Dossier
# -----------------------------------------------------------------------------
def test_no_duplicate_review_decision_and_no_in_memory_log():
    assert HumanReviewDecision is ReviewDecision
    hr = HumanReviewAgent()
    assert not hasattr(hr, "decisions_log")


def test_decision_ids_are_globally_unique_across_plans(agent, high_risk_gap):
    hr = HumanReviewAgent()
    plan_a = agent.generate_remediation_plan(high_risk_gap)
    plan_b = agent.generate_remediation_plan(high_risk_gap)

    hr.record_decision(plan_a, "Alice", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "Looks good")
    hr.record_decision(plan_b, "Bob", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "Looks good")

    dec_a = plan_a.review_decisions[0].decision_id
    dec_b = plan_b.review_decisions[0].decision_id
    assert dec_a != dec_b
    assert len(dec_a) <= 64
    assert len(dec_b) <= 64


def test_utc_timezone_aware_timestamps_and_timestamp_in_signature_hash(agent, high_risk_gap):
    hr = HumanReviewAgent()
    plan_1 = agent.generate_remediation_plan(high_risk_gap)
    plan_2 = plan_1.model_copy(deep=True)

    assert plan_1.created_at.tzinfo == timezone.utc

    t1 = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)
    t2 = t1 + timedelta(seconds=5)

    with patch("team3_remediation.human_review.datetime") as mock_dt:
        mock_dt.now.return_value = t1
        hr.record_decision(plan_1, "Alice", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "Same comment")

    with patch("team3_remediation.human_review.datetime") as mock_dt:
        mock_dt.now.return_value = t2
        hr.record_decision(plan_2, "Alice", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "Same comment")

    d1 = plan_1.review_decisions[0]
    d2 = plan_2.review_decisions[0]
    assert d1.timestamp == t1
    assert d1.timestamp.tzinfo == timezone.utc
    assert d1.signature_hash != d2.signature_hash
    assert len(d1.signature_hash) == 64


def test_signature_hash_verifiable_against_pre_decision_plan_hash(agent, high_risk_gap):
    hr = HumanReviewAgent()
    plan = agent.generate_remediation_plan(high_risk_gap)
    pre_hash = plan.audit_hash

    hr.record_decision(plan, "Alice", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "Approved rev 1")
    d = plan.review_decisions[0]
    expected_payload = json.dumps(
        {
            "remediation_id": plan.remediation_id,
            "revision": 1,
            "plan_audit_hash": pre_hash,
            "reviewer_name": "Alice",
            "reviewer_role": "CHIEF_RISK_OFFICER",
            "decision": "APPROVED",
            "comments": "Approved rev 1",
            "timestamp": d.timestamp.isoformat(),
        },
        sort_keys=True,
    )
    assert d.signature_hash == hashlib.sha256(expected_payload.encode("utf-8")).hexdigest()
    assert plan.audit_hash != pre_hash


def test_revision_tracking_and_quorum_reset_on_changes_requested(agent, high_risk_gap):
    hr = HumanReviewAgent()
    plan = agent.generate_remediation_plan(high_risk_gap)
    assert plan.revision == 1
    assert plan.review_status == ReviewStatus.PENDING_APPROVAL

    # 1. CRO approves revision 1
    hr.record_decision(plan, "CRO User", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "OK rev 1")
    assert plan.review_status == ReviewStatus.PENDING_APPROVAL

    # 2. GC requests changes on revision 1
    hr.record_decision(plan, "GC User", "GENERAL_COUNSEL", ReviewStatus.CHANGES_REQUESTED, "Add audit SLA")
    assert plan.review_status == ReviewStatus.CHANGES_REQUESTED
    assert plan.review_decisions[-1].revision == 1

    # Cannot approve directly while unrevised CHANGES_REQUESTED
    with pytest.raises(ValueError):
        hr.record_decision(plan, "HoC User", "HEAD_OF_COMPLIANCE", ReviewStatus.APPROVED, "Premature")

    # 3. Apply revision -> bumps to revision 2 and resets to PENDING_APPROVAL
    hr.apply_revision(plan, "GENERAL_COUNSEL", "Add audit SLA")
    assert plan.revision == 2
    assert plan.review_status == ReviewStatus.PENDING_APPROVAL
    assert any("rev 1" in ac and "Add audit SLA" in ac for ac in plan.tickets[0].acceptance_criteria)

    # 4. GC and Head of Compliance approve revision 2 -> must NOT be APPROVED yet because CRO only approved rev 1
    hr.record_decision(plan, "GC User", "GENERAL_COUNSEL", ReviewStatus.APPROVED, "OK rev 2")
    hr.record_decision(plan, "HoC User", "HEAD_OF_COMPLIANCE", ReviewStatus.APPROVED, "OK rev 2")
    assert plan.review_status == ReviewStatus.PENDING_APPROVAL

    # 5. CRO re-approves revision 2 -> now quorum is satisfied
    hr.record_decision(plan, "CRO User", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "OK rev 2")
    assert plan.review_status == ReviewStatus.APPROVED


from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


def _patch_sqlite_store(monkeypatch):
    from app.models import RemediationDecisionRecord, RemediationPlanRecord

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    RemediationPlanRecord.__table__.create(bind=engine)
    RemediationDecisionRecord.__table__.create(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    monkeypatch.setattr(remediation_store, "SessionLocal", TestingSession)
    monkeypatch.setattr(remediation_store, "RemediationPlanRecord", RemediationPlanRecord)
    monkeypatch.setattr(remediation_store, "RemediationDecisionRecord", RemediationDecisionRecord)
    return TestingSession, RemediationDecisionRecord


def test_store_tenant_isolation_and_multi_plan_decisions(agent, high_risk_gap, monkeypatch):
    TestingSession, RemediationDecisionRecord = _patch_sqlite_store(monkeypatch)

    hr = HumanReviewAgent()
    plan_a = agent.generate_remediation_plan(high_risk_gap)
    plan_b = agent.generate_remediation_plan(high_risk_gap)

    remediation_store.save_plan(plan_a, tenant_id="tenant-a")
    remediation_store.save_plan(plan_b, tenant_id="tenant-b")

    assert remediation_store.get_plan(plan_a.remediation_id, tenant_id="tenant-a") is not None
    assert remediation_store.get_plan(plan_a.remediation_id, tenant_id="tenant-b") is None
    with pytest.raises(PermissionError):
        remediation_store.save_plan(plan_a, tenant_id="tenant-b")

    hr.record_decision(plan_a, "Alice", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "Approve A")
    hr.record_decision(plan_b, "Bob", "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED, "Approve B")

    remediation_store.record_decision_in_db(plan_a, plan_a.review_decisions[-1], tenant_id="tenant-a")
    remediation_store.record_decision_in_db(plan_b, plan_b.review_decisions[-1], tenant_id="tenant-b")
    with TestingSession() as session:
        assert len(session.scalars(select(RemediationDecisionRecord)).all()) == 2

def test_transactional_decisions_preserve_previous_reviews(
    agent, high_risk_gap, monkeypatch
):
    TestingSession, RemediationDecisionRecord = _patch_sqlite_store(monkeypatch)

    hr = HumanReviewAgent()

    initial_plan = agent.generate_remediation_plan(high_risk_gap)
    remediation_store.save_plan(initial_plan, tenant_id="tenant-a")

    assert len(initial_plan.assigned_reviewers) >= 2

    role_a, role_b = initial_plan.assigned_reviewers[:2]

    result_a = remediation_store.record_human_decision_transactionally(
        plan_id=initial_plan.remediation_id,
        tenant_id="tenant-a",
        review_engine=hr,
        reviewer_name="Reviewer A",
        reviewer_role=role_a,
        decision=ReviewStatus.APPROVED,
        comments="First approval",
    )

    assert result_a is not None
    assert len(result_a.review_decisions) == 1

    result_b = remediation_store.record_human_decision_transactionally(
        plan_id=initial_plan.remediation_id,
        tenant_id="tenant-a",
        review_engine=hr,
        reviewer_name="Reviewer B",
        reviewer_role=role_b,
        decision=ReviewStatus.APPROVED,
        comments="Second approval",
    )

    assert result_b is not None

    persisted_plan = remediation_store.get_plan(
        initial_plan.remediation_id, tenant_id="tenant-a"
    )
    assert persisted_plan is not None

    with TestingSession() as session:
        decision_rows = session.scalars(
            select(RemediationDecisionRecord).where(
                RemediationDecisionRecord.remediation_id
                == initial_plan.remediation_id
            )
        ).all()

    assert len(decision_rows) == 2
    assert len(persisted_plan.review_decisions) == 2

    persisted_reviewers = {
        decision.reviewer_name for decision in persisted_plan.review_decisions
    }
    assert persisted_reviewers == {"Reviewer A", "Reviewer B"}

    assert persisted_plan.audit_hash == hr.compute_plan_hash(persisted_plan)

    persisted_decision_ids = {
        decision.decision_id for decision in persisted_plan.review_decisions
    }
    stored_decision_ids = {row.decision_id for row in decision_rows}

    assert persisted_decision_ids == stored_decision_ids
    assert persisted_plan.audit_hash == hr.compute_plan_hash(persisted_plan)


def _make_request(tenant_id: str | None = None, *, header_tenant_id: str | None = None) -> Request:
    headers = []
    if header_tenant_id is not None:
        headers.append((b"x-tenant-id", header_tenant_id.encode("utf-8")))
    req = Request({"type": "http", "method": "GET", "path": "/", "headers": headers})
    if tenant_id is not None:
        req.state.tenant_id = tenant_id
    return req


def test_api_tenant_isolation_revision_and_no_shared_dossier_file(high_risk_gap, monkeypatch, tmp_path):
    _patch_sqlite_store(monkeypatch)

    shared_dossier = Path(remediation_api.__file__).resolve().parent.parent / "remediation_dossier.html"
    existed_before = shared_dossier.exists()

    # Unauthenticated request (even with spoofed X-Tenant-ID header) must fail closed with 401
    with pytest.raises(HTTPException) as exc_unauth:
        remediation_api.generate_remediation_plan(
            high_risk_gap, _make_request(None, header_tenant_id="tenant-a")
        )
    assert exc_unauth.value.status_code == 401

    # Create two plans under different authenticated tenants (spoofed header ignored)
    plan_a = remediation_api.generate_remediation_plan(
        high_risk_gap, _make_request("tenant-a", header_tenant_id="tenant-b")
    )
    plan_b = remediation_api.generate_remediation_plan(high_risk_gap, _make_request("tenant-b"))
    plan_a_id = plan_a.remediation_id
    plan_b_id = plan_b.remediation_id

    # Cross-tenant get, approve, and dossier must be rejected with 404
    with pytest.raises(HTTPException) as exc_get:
        remediation_api.get_remediation_plan(plan_a_id, _make_request("tenant-b"))
    assert exc_get.value.status_code == 404

    with pytest.raises(HTTPException) as exc_dos:
        remediation_api.get_visual_dossier(plan_a_id, _make_request("tenant-b"))
    assert exc_dos.value.status_code == 404

    with pytest.raises(HTTPException) as exc_app:
        remediation_api.record_human_approval(
            plan_a_id,
            remediation_api.ApprovalRequest(
                reviewer_name="Intruder",
                reviewer_role="CHIEF_RISK_OFFICER",
                decision=ReviewStatus.APPROVED,
                comments="Cross-tenant attempt",
            ),
            _make_request("tenant-b"),
        )
    assert exc_app.value.status_code == 404

    # Same-tenant get & dossier return plan-specific results without touching shared disk file
    fetched_a = remediation_api.get_remediation_plan(plan_a_id, _make_request("tenant-a"))
    assert fetched_a.remediation_id == plan_a_id

    dossier_a = remediation_api.get_visual_dossier(plan_a_id, _make_request("tenant-a"))
    dossier_b = remediation_api.get_visual_dossier(plan_b_id, _make_request("tenant-b"))
    dossier_a_html = dossier_a.body.decode("utf-8")
    dossier_b_html = dossier_b.body.decode("utf-8")
    assert dossier_a.status_code == 200 and plan_a_id in dossier_a_html and plan_b_id not in dossier_a_html
    assert dossier_b.status_code == 200 and plan_b_id in dossier_b_html and plan_a_id not in dossier_b_html
    if not existed_before:
        assert not shared_dossier.exists()

    # export_html_word_dossier backward compatibility
    out_file = tmp_path / "custom_dossier.html"
    remediation_api.remediation_agent.export_html_word_dossier(fetched_a, str(out_file))
    assert out_file.exists() and plan_a_id in out_file.read_text(encoding="utf-8")

    # API revision workflow: CRO approves rev 1 -> GC requests changes -> rev 2 requires all 3
    r1 = remediation_api.record_human_approval(
        plan_a_id,
        remediation_api.ApprovalRequest(
            reviewer_name="CRO",
            reviewer_role="CHIEF_RISK_OFFICER",
            decision=ReviewStatus.APPROVED,
            comments="ok",
        ),
        _make_request("tenant-a"),
    )
    assert r1["review_status"] == "PENDING_APPROVAL"

    r2 = remediation_api.record_human_approval(
        plan_a_id,
        remediation_api.ApprovalRequest(
            reviewer_name="GC",
            reviewer_role="GENERAL_COUNSEL",
            decision=ReviewStatus.CHANGES_REQUESTED,
            comments="Clarify SLA",
        ),
        _make_request("tenant-a"),
    )
    assert r2["iteration"] == 2
    assert r2["revision"] == 2
    assert r2["review_status"] == "PENDING_APPROVAL"

    # GC + HoC approve rev 2 -> still PENDING_APPROVAL until CRO re-approves rev 2
    remediation_api.record_human_approval(
        plan_a_id,
        remediation_api.ApprovalRequest(
            reviewer_name="GC",
            reviewer_role="GENERAL_COUNSEL",
            decision=ReviewStatus.APPROVED,
            comments="ok2",
        ),
        _make_request("tenant-a"),
    )
    r_hoc = remediation_api.record_human_approval(
        plan_a_id,
        remediation_api.ApprovalRequest(
            reviewer_name="HoC",
            reviewer_role="HEAD_OF_COMPLIANCE",
            decision=ReviewStatus.APPROVED,
            comments="ok2",
        ),
        _make_request("tenant-a"),
    )
    assert r_hoc["review_status"] == "PENDING_APPROVAL"

    r_cro2 = remediation_api.record_human_approval(
        plan_a_id,
        remediation_api.ApprovalRequest(
            reviewer_name="CRO",
            reviewer_role="CHIEF_RISK_OFFICER",
            decision=ReviewStatus.APPROVED,
            comments="ok2",
        ),
        _make_request("tenant-a"),
    )
    assert r_cro2["review_status"] == "APPROVED"

    # Further decision on already-APPROVED plan is rejected with 409 Conflict
    with pytest.raises(HTTPException) as exc_conflict:
        remediation_api.record_human_approval(
            plan_a_id,
            remediation_api.ApprovalRequest(
                reviewer_name="CRO",
                reviewer_role="CHIEF_RISK_OFFICER",
                decision=ReviewStatus.APPROVED,
                comments="duplicate",
            ),
            _make_request("tenant-a"),
        )
    assert exc_conflict.value.status_code == 409


@pytest.mark.parametrize(
    "disallowed_status",
    [
        ReviewStatus.DRAFT,
        ReviewStatus.PENDING_APPROVAL,
        ReviewStatus.DISPATCHED,
        ReviewStatus.BLOCKED_LOW_CONFIDENCE,
    ],
)
def test_disallowed_reviewer_decisions_rejected(agent, high_risk_gap, disallowed_status):
    hr = HumanReviewAgent()
    plan = agent.generate_remediation_plan(high_risk_gap)

    with pytest.raises(ValueError, match="Invalid reviewer decision"):
        hr.record_decision(
            plan=plan,
            reviewer_name="CRO",
            reviewer_role="CHIEF_RISK_OFFICER",
            decision=disallowed_status,
            comments="invalid status",
        )
    assert len(plan.review_decisions) == 0

    with pytest.raises(ValidationError):
        remediation_api.ApprovalRequest(
            reviewer_name="CRO",
            reviewer_role="CHIEF_RISK_OFFICER",
            decision=disallowed_status,
            comments="invalid status",
        )

    approve_route = next(
        r
        for r in remediation_api.router.routes
        if getattr(r, "path", None) == "/v1/compliance/remediate/{plan_id}/approve"
    )
    body_field = approve_route.dependant.body_params[0]
    _, errors = body_field.validate(
        {
            "reviewer_name": "CRO",
            "reviewer_role": "CHIEF_RISK_OFFICER",
            "decision": disallowed_status.value,
            "comments": "invalid status",
        },
        {},
        loc=("body",),
    )
    assert errors


def test_workflow_graph_redraft_carries_incremented_revision(high_risk_gap):
    workflow = RemediationGraphWorkflow()
    state = RemediationState(high_risk_gap.model_copy(deep=True))

    state = workflow.node_draft_remediation(state)
    assert state.iteration == 1
    assert state.plan.revision == 1

    state = workflow.node_human_review_gate(
        state=state,
        reviewer_name="GC",
        reviewer_role="GENERAL_COUNSEL",
        decision=ReviewStatus.CHANGES_REQUESTED,
        comments="Add quarterly audit evidence requirement",
    )
    assert workflow.route_after_review(state) == "redraft"
    assert state.iteration == 2

    state = workflow.node_draft_remediation(state)
    assert state.plan.revision == 2
    assert state.plan.audit_hash == workflow.human_review_agent.compute_plan_hash(state.plan)

    state = workflow.node_human_review_gate(
        state=state,
        reviewer_name="GC",
        reviewer_role="GENERAL_COUNSEL",
        decision=ReviewStatus.CHANGES_REQUESTED,
        comments="Clarify SLA",
    )
    assert workflow.route_after_review(state) == "redraft"
    assert state.iteration == 3

    state = workflow.node_draft_remediation(state)
    assert state.plan.revision == 3

    for role in state.plan.assigned_reviewers:
        state = workflow.node_human_review_gate(
            state=state,
            reviewer_name=f"Officer ({role})",
            reviewer_role=role,
            decision=ReviewStatus.APPROVED,
            comments="Approved rev 3",
        )
    assert all(d.revision == 3 for d in state.plan.review_decisions)
    assert workflow.route_after_review(state) == "dispatch"


def test_phase3_action_and_resolution_evidence_schemas():
    assert {s.value for s in ActionStatus} == {
        "OPEN",
        "IN_PROGRESS",
        "RESOLVED",
        "VERIFIED",
        "WAIVED",
    }
    assert {v.value for v in EvidenceVerificationVerdict} == {
        "PENDING",
        "VERIFIED",
        "FAILED",
        "NEEDS_HUMAN",
    }

    action = RemediationAction(
        action_id="ACT-001",
        remediation_id="REM-12345678",
        tenant_id="tenant-a",
        artifact_type="ticket",
        artifact_key="TIK-REM-12345678-KYC-01",
        title="Implement mandatory geotagging",
        owner_role="Lead Mobile Engineer",
    )
    assert action.status == ActionStatus.OPEN
    assert action.created_at.tzinfo == timezone.utc
    assert action.updated_at.tzinfo == timezone.utc

    ev_in = ResolutionEvidenceInput(
        action_id=action.action_id,
        evidence_type="TICKET_COMPLETION",
        description="Merged PR #42 and passed staging tests",
        artifact_ref="git://repo/pull/42",
        artifact_sha256="a" * 64,
        submitted_by="eng-lead",
    )
    assert ev_in.submitted_at.tzinfo == timezone.utc

    with pytest.raises(ValidationError):
        ResolutionEvidenceInput(
            action_id=action.action_id,
            evidence_type="TICKET_COMPLETION",
            description="Bad hash",
            artifact_ref="git://repo/pull/42",
            artifact_sha256="not-a-sha256",
            submitted_by="eng-lead",
        )

    ev = RemediationResolutionEvidence(
        evidence_id="EVID-001",
        remediation_id="REM-12345678",
        action_id=action.action_id,
        tenant_id="tenant-a",
        evidence_type=ev_in.evidence_type,
        description=ev_in.description,
        artifact_ref=ev_in.artifact_ref,
        artifact_sha256=ev_in.artifact_sha256,
        submitted_by=ev_in.submitted_by,
    )
    assert ev.verification_verdict == EvidenceVerificationVerdict.PENDING
    assert ev.verification_issues == []


def test_phase3_sha256_normalization_whitespace_and_invalid_enums():
    upper_hash = "ABCDEF01" * 8
    ev_in = ResolutionEvidenceInput(
        action_id="  ACT-001  ",
        evidence_type="  TICKET_COMPLETION  ",
        description="  Verified fix  ",
        artifact_ref="  s3://bucket/proof.pdf  ",
        artifact_sha256=upper_hash,
        submitted_by="  eng-lead  ",
    )
    assert ev_in.artifact_sha256 == upper_hash.lower()
    assert ev_in.action_id == "ACT-001"
    assert ev_in.submitted_by == "eng-lead"

    ev = RemediationResolutionEvidence(
        evidence_id="  EVID-002  ",
        remediation_id="  REM-12345678  ",
        action_id="  ACT-001  ",
        tenant_id="  tenant-a  ",
        evidence_type="  TEST  ",
        description="  Desc  ",
        artifact_ref="  s3://bucket/proof.pdf  ",
        artifact_sha256=upper_hash,
        submitted_by="  eng-lead  ",
        vault_entry_id="  AEV-123  ",
    )
    assert ev.artifact_sha256 == upper_hash.lower()
    assert ev.tenant_id == "tenant-a"
    assert ev.vault_entry_id == "AEV-123"

    act_trimmed = RemediationAction(
        action_id="  ACT-002  ",
        remediation_id="  REM-12345678  ",
        tenant_id="  tenant-a  ",
        artifact_type="  ticket  ",
        artifact_key="  TIK-02  ",
        title="  Update control  ",
        owner_role="  CRO  ",
    )
    assert act_trimmed.action_id == "ACT-002"
    assert act_trimmed.tenant_id == "tenant-a"
    assert act_trimmed.owner_role == "CRO"

    # Reject invalid ActionStatus and EvidenceVerificationVerdict
    with pytest.raises(ValidationError):
        RemediationAction(
            action_id="ACT-BAD",
            remediation_id="REM-12345678",
            artifact_type="ticket",
            artifact_key="TIK-01",
            title="Bad status",
            status="NOT_A_VALID_STATUS",
        )

    with pytest.raises(ValidationError):
        RemediationResolutionEvidence(
            evidence_id="EVID-BAD",
            remediation_id="REM-12345678",
            action_id="ACT-001",
            evidence_type="TEST",
            description="Bad verdict",
            artifact_ref="ref",
            artifact_sha256="a" * 64,
            submitted_by="eng",
            verification_verdict="BAD_VERDICT",
        )

    # Reject blank and whitespace-only values across required fields (including tenant_id)
    for bad in ("", "   ", "\t\n"):
        for field in ("action_id", "remediation_id", "tenant_id", "artifact_type", "artifact_key", "title"):
            kwargs = {
                "action_id": "ACT-1",
                "remediation_id": "REM-1",
                "tenant_id": "tenant-a",
                "artifact_type": "ticket",
                "artifact_key": "TIK-1",
                "title": "Title",
            }
            kwargs[field] = bad
            with pytest.raises(ValidationError):
                RemediationAction(**kwargs)

        for field in ("action_id", "evidence_type", "description", "artifact_ref", "submitted_by"):
            kwargs = {
                "action_id": "ACT-1",
                "evidence_type": "TEST",
                "description": "Desc",
                "artifact_ref": "ref",
                "artifact_sha256": "a" * 64,
                "submitted_by": "eng",
            }
            kwargs[field] = bad
            with pytest.raises(ValidationError):
                ResolutionEvidenceInput(**kwargs)

        for field in (
            "evidence_id",
            "remediation_id",
            "action_id",
            "tenant_id",
            "evidence_type",
            "description",
            "artifact_ref",
            "submitted_by",
        ):
            kwargs = {
                "evidence_id": "EVID-1",
                "remediation_id": "REM-1",
                "action_id": "ACT-1",
                "tenant_id": "tenant-a",
                "evidence_type": "TEST",
                "description": "Desc",
                "artifact_ref": "ref",
                "artifact_sha256": "a" * 64,
                "submitted_by": "eng",
            }
            kwargs[field] = bad
            with pytest.raises(ValidationError):
                RemediationResolutionEvidence(**kwargs)
