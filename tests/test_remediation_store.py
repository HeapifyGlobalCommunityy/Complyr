"""Focused tests for Phase 3 Task 2A: Remediation Store Layer."""

from __future__ import annotations

import os
import sys
import types
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Guard SQLite execution when psycopg / alembic are not installed on host Python.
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


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(TSVECTOR, "sqlite")
def _compile_tsvector_sqlite(_type, _compiler, **_kw):
    return "TEXT"


from app.models import (  # noqa: E402
    AuditEvidenceEntry,
    RemediationActionRecord,
    RemediationDecisionRecord,
    RemediationPlanRecord,
    RemediationResolutionEvidenceRecord,
)
from team3_remediation import store as remediation_store  # noqa: E402
from team3_remediation.remediation_agent import RemediationAgent  # noqa: E402
from team3_remediation.schemas import (  # noqa: E402
    ActionStatus,
    EvidenceVerificationVerdict,
    ImpactAssessmentInput,
    RemediationPlan,
    ResolutionEvidenceInput,
    ReviewStatus,
    RiskSeverity,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _make_sample_plan(
    *,
    remediation_id: str | None = None,
    review_status: ReviewStatus = ReviewStatus.APPROVED,
    severity: RiskSeverity = RiskSeverity.HIGH,
) -> RemediationPlan:
    impact = ImpactAssessmentInput(
        impact_id=f"imp-{uuid.uuid4().hex[:8]}",
        regulation_source="RBI Master Direction on IT Governance",
        clause_id="Clause 7.4",
        clause_text="NBFCs shall enforce quarterly cryptographic key rotation and immutable audit logs.",
        citations=["rbi:it-gov-2023#clause-7.4"],
        nbfc_layer="middle_layer",
        impacted_product="personal_loan_dla",
        impacted_journey="loan_disbursal",
        impacted_vendor="VendorKMS",
        impacted_components=["consent_screen", "kms_service"],
        gap_description="Quarterly key rotation and immutable logging are missing.",
        risk_severity=severity,
        compliance_deadline="2026-06-30",
        verification_confidence=0.95 if severity == RiskSeverity.HIGH else 0.90,
    )
    plan = RemediationAgent().generate_remediation_plan(impact)
    if remediation_id is not None:
        plan.remediation_id = remediation_id
    plan.review_status = review_status
    return plan


@pytest.fixture
def sqlite_store(monkeypatch):
    """Provide an isolated SQLite DB with foreign keys enabled wired into team3_remediation.store."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    tables = [
        RemediationPlanRecord.__table__,
        RemediationDecisionRecord.__table__,
        AuditEvidenceEntry.__table__,
        RemediationActionRecord.__table__,
        RemediationResolutionEvidenceRecord.__table__,
    ]
    for tbl in tables:
        tbl.create(bind=engine)

    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    monkeypatch.setattr(remediation_store, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(remediation_store, "RemediationPlanRecord", RemediationPlanRecord)
    monkeypatch.setattr(remediation_store, "RemediationDecisionRecord", RemediationDecisionRecord)
    monkeypatch.setattr(remediation_store, "RemediationActionRecord", RemediationActionRecord)
    monkeypatch.setattr(
        remediation_store, "RemediationResolutionEvidenceRecord", RemediationResolutionEvidenceRecord
    )
    monkeypatch.setattr(remediation_store, "AuditEvidenceEntry", AuditEvidenceEntry)

    try:
        yield TestingSessionLocal
    finally:
        engine.dispose()


def _insert_vault_entry(session_factory, *, entry_id: str, tenant_id: str, workflow_id: str) -> AuditEvidenceEntry:
    with session_factory() as db:
        entry = AuditEvidenceEntry(
            entry_id=entry_id,
            tenant_id=tenant_id,
            workflow_id=workflow_id,
            sequence_no=1,
            event_type="audit.evidence_attached",
            subject_type="remediation_action",
            subject_id="act-1",
            actor_id="engineer-1",
            actor_role="SECURITY_ENGINEER",
            payload_json={"note": "proof"},
            payload_sha256="a" * 64,
            prev_entry_hash="0" * 64,
            entry_hash=uuid.uuid4().hex.ljust(64, "b")[:64],
            artifact_ref=f"s3://vault/{entry_id}.pdf",
            artifact_sha256="c" * 64,
            recorded_at=_utcnow(),
        )
        db.add(entry)
        db.commit()
        return entry


def test_dispatch_approved_plan_creates_actions_and_marks_dispatched(sqlite_store):
    plan = _make_sample_plan(review_status=ReviewStatus.APPROVED)
    remediation_store.save_plan(plan, tenant_id="tenant-a")

    actions = remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")

    expected_count = (
        len(plan.policy_redlines)
        + len(plan.control_specifications)
        + len(plan.tickets)
        + len(plan.test_cases)
        + len(plan.vendor_items)
    )
    assert len(actions) == expected_count
    assert expected_count >= 5
    assert all(a.tenant_id == "tenant-a" for a in actions)
    assert all(a.remediation_id == plan.remediation_id for a in actions)
    assert all(a.status == ActionStatus.OPEN for a in actions)
    assert {a.artifact_type for a in actions} == {
        "policy_redline",
        "control",
        "ticket",
        "test_case",
        "vendor_item",
    }

    updated_plan = remediation_store.get_plan(plan.remediation_id, tenant_id="tenant-a")
    assert updated_plan is not None
    assert updated_plan.review_status == ReviewStatus.DISPATCHED


@pytest.mark.parametrize(
    "status",
    [ReviewStatus.PENDING_APPROVAL, ReviewStatus.DRAFT, ReviewStatus.REJECTED, ReviewStatus.CHANGES_REQUESTED],
)
def test_dispatch_rejects_non_approved_plan(sqlite_store, status):
    plan = _make_sample_plan(review_status=status)
    remediation_store.save_plan(plan, tenant_id="tenant-a")

    with pytest.raises(ValueError, match="APPROVED"):
        remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")

    with sqlite_store() as db:
        count = db.scalars(select(RemediationActionRecord)).all()
        assert count == []

    stored_plan = remediation_store.get_plan(plan.remediation_id, tenant_id="tenant-a")
    assert stored_plan is not None
    assert stored_plan.review_status == status


def test_repeated_dispatch_does_not_create_duplicate_actions(sqlite_store):
    plan = _make_sample_plan(review_status=ReviewStatus.APPROVED)
    remediation_store.save_plan(plan, tenant_id="tenant-a")

    first = remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")
    second = remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")

    assert [a.action_id for a in second] == [a.action_id for a in first]
    with sqlite_store() as db:
        rows = db.scalars(
            select(RemediationActionRecord).where(
                RemediationActionRecord.remediation_id == plan.remediation_id
            )
        ).all()
        assert len(rows) == len(first)


def test_cross_tenant_plan_action_and_evidence_access_rejected(sqlite_store):
    plan = _make_sample_plan(review_status=ReviewStatus.APPROVED)
    remediation_store.save_plan(plan, tenant_id="tenant-a")

    # Cross-tenant dispatch rejected before any action or status mutation (404/LookupError, no existence leak)
    with pytest.raises(LookupError, match="not found"):
        remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-b")

    plan_after = remediation_store.get_plan(plan.remediation_id, tenant_id="tenant-a")
    assert plan_after is not None
    assert plan_after.review_status == ReviewStatus.APPROVED

    # Dispatch legitimately as tenant-a
    actions = remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")
    target_action = actions[0]

    with pytest.raises(LookupError, match="not found"):
        remediation_store.get_actions(plan.remediation_id, tenant_id="tenant-b")

    with pytest.raises(LookupError, match="not found"):
        remediation_store.update_action_status(
            target_action.action_id,
            ActionStatus.IN_PROGRESS,
            tenant_id="tenant-b",
        )

    evidence = ResolutionEvidenceInput(
        action_id=target_action.action_id,
        evidence_type="TICKET_EXPORT",
        description="Resolved ticket screenshot",
        artifact_ref="s3://evidence/ticket.png",
        artifact_sha256="A" * 64,
        submitted_by="alice",
    )
    with pytest.raises(LookupError, match="not found"):
        remediation_store.save_resolution_evidence(plan.remediation_id, evidence, tenant_id="tenant-b")

    with pytest.raises(LookupError, match="not found"):
        remediation_store.get_resolution_evidence(plan.remediation_id, tenant_id="tenant-b")


def test_evidence_referencing_action_from_another_plan_is_rejected(sqlite_store):
    plan_one = _make_sample_plan(
        remediation_id="rem-plan-1", review_status=ReviewStatus.APPROVED
    )
    plan_two = _make_sample_plan(
        remediation_id="rem-plan-2", review_status=ReviewStatus.APPROVED
    )
    remediation_store.save_plan(plan_one, tenant_id="tenant-a")
    remediation_store.save_plan(plan_two, tenant_id="tenant-a")

    actions_one = remediation_store.create_actions_for_plan(plan_one.remediation_id, tenant_id="tenant-a")
    remediation_store.create_actions_for_plan(plan_two.remediation_id, tenant_id="tenant-a")

    cross_plan_evidence = ResolutionEvidenceInput(
        action_id=actions_one[0].action_id,
        evidence_type="CONFIG_EXPORT",
        description="Wrong plan action reference",
        artifact_ref="s3://evidence/wrong-plan.json",
        artifact_sha256="b" * 64,
        submitted_by="alice",
    )

    with pytest.raises(ValueError, match="does not belong to plan"):
        remediation_store.save_resolution_evidence(
            plan_two.remediation_id,
            cross_plan_evidence,
            tenant_id="tenant-a",
        )

    assert remediation_store.get_resolution_evidence(plan_two.remediation_id, tenant_id="tenant-a") == []


def test_evidence_vault_entry_tenant_check_and_successful_save(sqlite_store):
    plan = _make_sample_plan(review_status=ReviewStatus.APPROVED)
    remediation_store.save_plan(plan, tenant_id="tenant-a")
    actions = remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")
    action = actions[0]

    _insert_vault_entry(sqlite_store, entry_id="vault-other", tenant_id="tenant-b", workflow_id="wf-b")
    _insert_vault_entry(sqlite_store, entry_id="vault-own", tenant_id="tenant-a", workflow_id="wf-a")

    evidence_payload = ResolutionEvidenceInput(
        action_id=action.action_id,
        evidence_type="SIGNED_ATTESTATION",
        description="Signed policy attestation PDF",
        artifact_ref="s3://evidence/policy-signed.pdf",
        artifact_sha256="ABCDEF0123456789" * 4,
        submitted_by="compliance-lead",
    )

    # Cross-tenant vault entry rejected without revealing existence
    with pytest.raises(LookupError, match="not found"):
        remediation_store.save_resolution_evidence(
            plan.remediation_id,
            evidence_payload,
            tenant_id="tenant-a",
            vault_entry_id="vault-other",
        )
    assert remediation_store.get_resolution_evidence(plan.remediation_id, tenant_id="tenant-a") == []

    # Same-tenant vault entry accepted, sha256 normalized, initial verdict PENDING
    saved = remediation_store.save_resolution_evidence(
        plan.remediation_id,
        evidence_payload,
        tenant_id="tenant-a",
        vault_entry_id="vault-own",
    )
    assert saved.remediation_id == plan.remediation_id
    assert saved.action_id == action.action_id
    assert saved.tenant_id == "tenant-a"
    assert saved.artifact_sha256 == ("abcdef0123456789" * 4)
    assert saved.verification_verdict == EvidenceVerificationVerdict.PENDING
    assert saved.verification_issues == []
    assert saved.vault_entry_id == "vault-own"

    fetched = remediation_store.get_resolution_evidence(
        plan.remediation_id, tenant_id="tenant-a", action_id=action.action_id
    )
    assert len(fetched) == 1
    assert fetched[0].evidence_id == saved.evidence_id


def test_action_status_transitions_valid_and_invalid(sqlite_store):
    plan = _make_sample_plan(review_status=ReviewStatus.APPROVED)
    remediation_store.save_plan(plan, tenant_id="tenant-a")
    actions = remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")
    action = actions[0]

    # Invalid jump OPEN -> VERIFIED must fail without modifying DB
    with pytest.raises(ValueError, match="Invalid action status transition"):
        remediation_store.update_action_status(
            action.action_id,
            ActionStatus.VERIFIED,
            tenant_id="tenant-a",
        )

    # Valid path: OPEN -> IN_PROGRESS -> RESOLVED -> VERIFIED
    in_progress = remediation_store.update_action_status(
        action.action_id,
        ActionStatus.IN_PROGRESS,
        tenant_id="tenant-a",
        plan_id=plan.remediation_id,
        external_ref="JIRA-101",
    )
    assert in_progress.status == ActionStatus.IN_PROGRESS
    assert in_progress.external_ref == "JIRA-101"

    resolved = remediation_store.update_action_status(
        action.action_id, ActionStatus.RESOLVED, tenant_id="tenant-a"
    )
    assert resolved.status == ActionStatus.RESOLVED

    verified = remediation_store.update_action_status(
        action.action_id, ActionStatus.VERIFIED, tenant_id="tenant-a"
    )
    assert verified.status == ActionStatus.VERIFIED

    # Terminal VERIFIED -> OPEN rejected
    with pytest.raises(ValueError, match="Invalid action status transition"):
        remediation_store.update_action_status(
            action.action_id, ActionStatus.OPEN, tenant_id="tenant-a"
        )

    # Second action: WAIVED -> VERIFIED rejected, WAIVED -> OPEN allowed
    second_action = actions[1]
    waived = remediation_store.update_action_status(
        second_action.action_id, ActionStatus.WAIVED, tenant_id="tenant-a"
    )
    assert waived.status == ActionStatus.WAIVED

    with pytest.raises(ValueError, match="Invalid action status transition"):
        remediation_store.update_action_status(
            second_action.action_id, ActionStatus.VERIFIED, tenant_id="tenant-a"
        )

    reopened = remediation_store.update_action_status(
        second_action.action_id, ActionStatus.OPEN, tenant_id="tenant-a"
    )
    assert reopened.status == ActionStatus.OPEN


def test_failed_operations_leave_no_partial_database_changes(sqlite_store, monkeypatch):
    plan = _make_sample_plan(review_status=ReviewStatus.APPROVED)
    remediation_store.save_plan(plan, tenant_id="tenant-a")

    original_commit = None

    class _FailingSession:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def commit(self):
            raise RuntimeError("simulated commit failure during action creation")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self._inner.close()

    def _failing_session_factory():
        return _FailingSession(sqlite_store())

    monkeypatch.setattr(remediation_store, "SessionLocal", _failing_session_factory)

    with pytest.raises(RuntimeError, match="simulated commit failure"):
        remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")

    # Restore working SessionLocal and verify zero actions and unchanged plan status
    monkeypatch.setattr(remediation_store, "SessionLocal", sqlite_store)
    assert remediation_store.get_actions(plan.remediation_id, tenant_id="tenant-a") == []
    stored = remediation_store.get_plan(plan.remediation_id, tenant_id="tenant-a")
    assert stored is not None
    assert stored.review_status == ReviewStatus.APPROVED

    # Dispatch succeeds now, then simulate failure during evidence save
    actions = remediation_store.create_actions_for_plan(plan.remediation_id, tenant_id="tenant-a")
    monkeypatch.setattr(remediation_store, "SessionLocal", _failing_session_factory)
    evidence = ResolutionEvidenceInput(
        action_id=actions[0].action_id,
        evidence_type="LOG_BUNDLE",
        description="Audit logs",
        artifact_ref="s3://evidence/logs.zip",
        artifact_sha256="d" * 64,
        submitted_by="ops-user",
    )
    with pytest.raises(RuntimeError, match="simulated commit failure"):
        remediation_store.save_resolution_evidence(plan.remediation_id, evidence, tenant_id="tenant-a")

    monkeypatch.setattr(remediation_store, "SessionLocal", sqlite_store)
    assert remediation_store.get_resolution_evidence(plan.remediation_id, tenant_id="tenant-a") == []
