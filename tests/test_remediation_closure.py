"""Tests for Phase 3 Task 2C: Resolution Evidence Verification and Verified Closure."""

from __future__ import annotations

import hashlib
import os
import sys
import types
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException, Request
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


from app.audit_vault import AuditVaultService  # noqa: E402
from app.models import (  # noqa: E402
    AuditEvidenceEntry,
    AuditEvidencePack,
    RemediationActionRecord,
    RemediationDecisionRecord,
    RemediationPlanRecord,
    RemediationResolutionEvidenceRecord,
)
from team3_remediation import api as remediation_api  # noqa: E402
from team3_remediation import store as remediation_store  # noqa: E402
from team3_remediation.schemas import (  # noqa: E402
    ActionStatus,
    EvidenceVerificationVerdict,
    ImpactAssessmentInput,
    ResolutionEvidenceInput,
    ReviewStatus,
    RiskSeverity,
)


def _make_request(tenant_id: str) -> Request:
    req = Request({"type": "http", "method": "POST", "path": "/", "headers": []})
    req.state.tenant_id = tenant_id
    return req


def _make_gap(severity: RiskSeverity = RiskSeverity.LOW) -> ImpactAssessmentInput:
    return ImpactAssessmentInput(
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
        verification_confidence=0.90 if severity == RiskSeverity.LOW else 0.95,
    )


def _write_artifact(tmp_path: Path, name: str, content: bytes) -> tuple[Path, str]:
    path = tmp_path / name
    path.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    return path, digest


@pytest.fixture
def closure_db(monkeypatch):
    """Isolated SQLite DB (with AuditEvidencePack and FKs) wired into remediation_store."""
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

    for tbl in (
        RemediationPlanRecord.__table__,
        RemediationDecisionRecord.__table__,
        AuditEvidenceEntry.__table__,
        AuditEvidencePack.__table__,
        RemediationActionRecord.__table__,
        RemediationResolutionEvidenceRecord.__table__,
    ):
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
    monkeypatch.setattr(remediation_store, "AuditEvidencePack", AuditEvidencePack)

    try:
        yield TestingSessionLocal
    finally:
        engine.dispose()


def _approve_high_risk_plan(plan_id: str, req: Request) -> None:
    for role in ("CHIEF_RISK_OFFICER", "GENERAL_COUNSEL", "HEAD_OF_COMPLIANCE"):
        remediation_api.record_human_approval(
            plan_id,
            remediation_api.ApprovalRequest(
                reviewer_name=f"Signer-{role}",
                reviewer_role=role,
                decision=ReviewStatus.APPROVED,
                comments="Approved for execution",
            ),
            req,
        )


def test_closure_routes_registered():
    registered = {
        (tuple(sorted(getattr(route, "methods", ()))), getattr(route, "path", None))
        for route in remediation_api.router.routes
    }
    assert (
        ("POST",),
        "/v1/compliance/remediate/{plan_id}/evidence/{evidence_id}/verify",
    ) in registered
    assert (("POST",), "/v1/compliance/remediate/{plan_id}/close") in registered


def test_valid_evidence_verified_updates_action_and_records_vault_events(closure_db, tmp_path):
    req_a = _make_request("tenant-a")
    plan = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    actions = remediation_api.dispatch_remediation_plan(plan.remediation_id, req_a)
    action = actions[0]

    remediation_api.update_plan_action_status(
        plan.remediation_id,
        action.action_id,
        remediation_api.ActionStatusUpdateRequest(status=ActionStatus.RESOLVED),
        req_a,
    )

    artifact_path, digest = _write_artifact(tmp_path, "kms-proof.json", b'{"rotation_days": 90}')
    ev = remediation_api.submit_resolution_evidence(
        plan.remediation_id,
        ResolutionEvidenceInput(
            action_id=action.action_id,
            evidence_type="CONFIG_EXPORT",
            description="KMS rotation config verified",
            artifact_ref=artifact_path.as_uri(),
            artifact_sha256=digest.upper(),
            submitted_by="eng-1",
        ),
        req_a,
    )
    assert ev.verification_verdict == EvidenceVerificationVerdict.PENDING
    assert ev.vault_entry_id is not None

    verified_ev = remediation_api.verify_plan_evidence(
        plan.remediation_id,
        ev.evidence_id,
        req_a,
        remediation_api.VerifyEvidenceRequest(
            signoff={"reviewer_id": "CRO-1", "reviewer_role": "CHIEF_RISK_OFFICER"},
        ),
    )
    assert verified_ev.verification_verdict == EvidenceVerificationVerdict.VERIFIED
    assert verified_ev.verification_issues == []

    updated_actions = remediation_api.list_plan_actions(plan.remediation_id, req_a)
    verified_action = next(a for a in updated_actions if a.action_id == action.action_id)
    assert verified_action.status == ActionStatus.VERIFIED

    vault = AuditVaultService(session_factory=closure_db)
    events = vault.get_events(tenant_id="tenant-a", workflow_id=plan.remediation_id)
    assert [e["event_type"] for e in events] == [
        "remediation.evidence_submitted",
        "remediation.evidence_verified",
    ]
    chain = vault.verify_chain(tenant_id="tenant-a", workflow_id=plan.remediation_id)
    assert chain["valid"] is True


def test_invalid_hash_period_and_missing_signoff_rejected(closure_db, tmp_path):
    req_a = _make_request("tenant-a")
    plan = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    actions = remediation_api.dispatch_remediation_plan(plan.remediation_id, req_a)
    action = actions[0]
    remediation_api.update_plan_action_status(
        plan.remediation_id,
        action.action_id,
        remediation_api.ActionStatusUpdateRequest(status=ActionStatus.RESOLVED),
        req_a,
    )

    artifact_path, _ = _write_artifact(tmp_path, "actual.bin", b"real-artifact-bytes")
    wrong_hash = "f" * 64
    ev = remediation_api.submit_resolution_evidence(
        plan.remediation_id,
        ResolutionEvidenceInput(
            action_id=action.action_id,
            evidence_type="CONFIG_EXPORT",
            description="Claimed wrong SHA-256",
            artifact_ref=str(artifact_path),
            artifact_sha256=wrong_hash,
            submitted_by="eng-1",
        ),
        req_a,
    )

    # 1. Invalid SHA-256 fails verification and does not promote action
    res_hash = remediation_api.verify_plan_evidence(
        plan.remediation_id,
        ev.evidence_id,
        req_a,
        remediation_api.VerifyEvidenceRequest(signoff={"reviewer_id": "CRO-1"}),
    )
    assert res_hash.verification_verdict == EvidenceVerificationVerdict.FAILED
    assert f"HASH_MISMATCH:{ev.evidence_id}" in res_hash.verification_issues

    # Fix file bytes to match hash, then verify OUT_OF_PERIOD and MISSING_SIGNOFF
    artifact_path.write_bytes(b"matching-later")
    real_sha = hashlib.sha256(b"matching-later").hexdigest()
    ev_period = remediation_api.submit_resolution_evidence(
        plan.remediation_id,
        ResolutionEvidenceInput(
            action_id=action.action_id,
            evidence_type="CONFIG_EXPORT",
            description="Outside period",
            artifact_ref=str(artifact_path),
            artifact_sha256=real_sha,
            submitted_by="eng-1",
            submitted_at=datetime.now(timezone.utc) - timedelta(days=30),
        ),
        req_a,
    )
    res_period = remediation_api.verify_plan_evidence(
        plan.remediation_id,
        ev_period.evidence_id,
        req_a,
        remediation_api.VerifyEvidenceRequest(
            period_start=datetime.now(timezone.utc) - timedelta(days=5),
            period_end=datetime.now(timezone.utc),
            signoff={"reviewer_id": "CRO-1"},
        ),
    )
    assert res_period.verification_verdict == EvidenceVerificationVerdict.FAILED
    assert f"OUT_OF_PERIOD:{ev_period.evidence_id}" in res_period.verification_issues

    # Missing signoff fails deterministic verification
    res_signoff = remediation_api.verify_plan_evidence(
        plan.remediation_id,
        ev_period.evidence_id,
        req_a,
        remediation_api.VerifyEvidenceRequest(
            period_start=datetime.now(timezone.utc) - timedelta(days=40),
            period_end=datetime.now(timezone.utc),
            require_signoff=True,
            signoff=None,
        ),
    )
    assert res_signoff.verification_verdict == EvidenceVerificationVerdict.FAILED
    assert "MISSING_SIGNOFF" in res_signoff.verification_issues

    actions_after = remediation_api.list_plan_actions(plan.remediation_id, req_a)
    assert next(a for a in actions_after if a.action_id == action.action_id).status == ActionStatus.RESOLVED


def test_inaccessible_artifact_and_inconclusive_human_review_never_verified(closure_db, tmp_path):
    req_a = _make_request("tenant-a")
    high_plan = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.HIGH), req_a)
    _approve_high_risk_plan(high_plan.remediation_id, req_a)
    actions = remediation_api.dispatch_remediation_plan(high_plan.remediation_id, req_a)
    action = actions[0]
    remediation_api.update_plan_action_status(
        high_plan.remediation_id,
        action.action_id,
        remediation_api.ActionStatusUpdateRequest(status=ActionStatus.RESOLVED),
        req_a,
    )

    # 1. Missing local file & remote S3 URI -> NEEDS_HUMAN, never VERIFIED
    ev_remote = remediation_api.submit_resolution_evidence(
        high_plan.remediation_id,
        ResolutionEvidenceInput(
            action_id=action.action_id,
            evidence_type="VENDOR_ATTESTATION",
            description="Remote artifact unavailable locally",
            artifact_ref="s3://external-bucket/unreadable-proof.pdf",
            artifact_sha256="a" * 64,
            submitted_by="eng-1",
        ),
        req_a,
    )
    res_remote = remediation_api.verify_plan_evidence(
        high_plan.remediation_id,
        ev_remote.evidence_id,
        req_a,
        remediation_api.VerifyEvidenceRequest(signoff={"reviewer_id": "CRO-1"}),
    )
    assert res_remote.verification_verdict == EvidenceVerificationVerdict.NEEDS_HUMAN
    assert f"ARTIFACT_INACCESSIBLE:{ev_remote.evidence_id}" in res_remote.verification_issues

    missing_path = tmp_path / "does-not-exist.pdf"
    ev_missing = remediation_api.submit_resolution_evidence(
        high_plan.remediation_id,
        ResolutionEvidenceInput(
            action_id=action.action_id,
            evidence_type="POLICY_PDF",
            description="Missing local path",
            artifact_ref=str(missing_path),
            artifact_sha256="b" * 64,
            submitted_by="eng-1",
        ),
        req_a,
    )
    res_missing = remediation_api.verify_plan_evidence(
        high_plan.remediation_id,
        ev_missing.evidence_id,
        req_a,
        remediation_api.VerifyEvidenceRequest(signoff={"reviewer_id": "CRO-1"}),
    )
    assert res_missing.verification_verdict == EvidenceVerificationVerdict.NEEDS_HUMAN
    assert f"ARTIFACT_INACCESSIBLE:{ev_missing.evidence_id}" in res_missing.verification_issues

    # 2. High-risk plan with require_signoff=False and no signoff is inconclusive -> NEEDS_HUMAN
    real_file, real_sha = _write_artifact(tmp_path, "high-risk-proof.pdf", b"signed-board-pdf")
    ev_high = remediation_api.submit_resolution_evidence(
        high_plan.remediation_id,
        ResolutionEvidenceInput(
            action_id=action.action_id,
            evidence_type="BOARD_MINUTES",
            description="Board minutes without explicit signoff",
            artifact_ref=str(real_file),
            artifact_sha256=real_sha,
            submitted_by="eng-1",
        ),
        req_a,
    )
    res_inconclusive = remediation_api.verify_plan_evidence(
        high_plan.remediation_id,
        ev_high.evidence_id,
        req_a,
        remediation_api.VerifyEvidenceRequest(require_signoff=False, signoff=None),
    )
    assert res_inconclusive.verification_verdict == EvidenceVerificationVerdict.NEEDS_HUMAN
    assert f"HUMAN_SIGNOFF_REQUIRED:{ev_high.evidence_id}" in res_inconclusive.verification_issues

    actions_after = remediation_api.list_plan_actions(high_plan.remediation_id, req_a)
    assert next(a for a in actions_after if a.action_id == action.action_id).status == ActionStatus.RESOLVED


def test_closure_gating_and_successful_verified_closure_with_evidence_pack(closure_db, tmp_path):
    req_a = _make_request("tenant-a")

    # 1. APPROVED plan (not DISPATCHED) cannot be closed directly
    approved_plan = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    assert approved_plan.review_status == ReviewStatus.APPROVED
    assert approved_plan.closure_verified is False

    with pytest.raises(HTTPException) as exc_approved:
        remediation_api.close_plan(approved_plan.remediation_id, req_a)
    assert exc_approved.value.status_code == 409

    # 2. DISPATCHED plan with OPEN / RESOLVED / unverified evidence cannot close
    actions = remediation_api.dispatch_remediation_plan(approved_plan.remediation_id, req_a)
    with pytest.raises(HTTPException) as exc_open:
        remediation_api.close_plan(approved_plan.remediation_id, req_a)
    assert exc_open.value.status_code == 409

    # Verify action[0] with real artifact, waive the rest EXCEPT leave action[1] OPEN first
    proof_path, proof_sha = _write_artifact(tmp_path, "redline-diff.patch", b"diff --git a/policy b/policy\n")
    remediation_api.update_plan_action_status(
        approved_plan.remediation_id,
        actions[0].action_id,
        remediation_api.ActionStatusUpdateRequest(status=ActionStatus.RESOLVED),
        req_a,
    )
    ev = remediation_api.submit_resolution_evidence(
        approved_plan.remediation_id,
        ResolutionEvidenceInput(
            action_id=actions[0].action_id,
            evidence_type="POLICY_DIFF",
            description="Updated NBFC policy clause",
            artifact_ref=str(proof_path),
            artifact_sha256=proof_sha,
            submitted_by="policy-owner",
        ),
        req_a,
    )
    # Still PENDING evidence -> closure must fail
    for act in actions[1:]:
        remediation_api.update_plan_action_status(
            approved_plan.remediation_id,
            act.action_id,
            remediation_api.ActionStatusUpdateRequest(status=ActionStatus.WAIVED),
            req_a,
        )
    remediation_api.update_plan_action_status(
        approved_plan.remediation_id,
        actions[0].action_id,
        remediation_api.ActionStatusUpdateRequest(status=ActionStatus.IN_PROGRESS),
        req_a,
    )
    remediation_api.update_plan_action_status(
        approved_plan.remediation_id,
        actions[0].action_id,
        remediation_api.ActionStatusUpdateRequest(status=ActionStatus.RESOLVED),
        req_a,
    )
    with pytest.raises(HTTPException) as exc_pending_ev:
        remediation_api.close_plan(approved_plan.remediation_id, req_a)
    assert exc_pending_ev.value.status_code == 409

    # Verify ev -> action[0] becomes VERIFIED; all remaining actions are WAIVED
    verified_ev = remediation_api.verify_plan_evidence(
        approved_plan.remediation_id,
        ev.evidence_id,
        req_a,
        remediation_api.VerifyEvidenceRequest(
            signoff={"reviewer_id": "CCO-01", "reviewer_role": "HEAD_OF_COMPLIANCE"}
        ),
    )
    assert verified_ev.verification_verdict == EvidenceVerificationVerdict.VERIFIED

    closure = remediation_api.close_plan(
        approved_plan.remediation_id,
        req_a,
        remediation_api.ClosePlanRequest(
            closed_by="CCO-01",
            actor_role="HEAD_OF_COMPLIANCE",
            notes="All controls verified and remaining items explicitly waived.",
        ),
    )
    assert closure.review_status == ReviewStatus.CLOSED
    assert closure.closure_verified is True
    assert closure.implementation_status == "VERIFIED_CLOSED"
    assert closure.verified_action_ids == [actions[0].action_id]
    assert closure.waived_action_ids == [a.action_id for a in actions[1:]]
    assert closure.evidence_ids == [ev.evidence_id]
    assert closure.artifact_refs == [str(proof_path)]

    closed_plan = remediation_api.get_remediation_plan(approved_plan.remediation_id, req_a)
    assert closed_plan.review_status == ReviewStatus.CLOSED
    assert closed_plan.closure_verified is True
    assert closed_plan.closure_pack_id == closure.pack_id
    assert closed_plan.closure_evidence_pack_ref == closure.evidence_pack_ref

    # Verify Audit Vault chain and Evidence Pack integrity
    vault = AuditVaultService(session_factory=closure_db)
    events = vault.get_events(tenant_id="tenant-a", workflow_id=approved_plan.remediation_id)
    assert [e["event_type"] for e in events] == [
        "remediation.evidence_submitted",
        "remediation.evidence_verified",
        "remediation.plan_closed",
    ]
    pack = vault.get_evidence_pack(closure.pack_id, tenant_id="tenant-a")
    assert pack is not None
    assert pack["artifact_refs"] == [str(proof_path)]
    assert pack["manifest"]["canonical_payload"]["evidence_records"][0]["artifact_sha256"] == proof_sha
    pack_check = vault.verify_pack(closure.pack_id, tenant_id="tenant-a")
    assert pack_check["valid"] is True

    # Already CLOSED plan rejects re-closing or further action/evidence changes
    with pytest.raises(HTTPException) as exc_reclose:
        remediation_api.close_plan(approved_plan.remediation_id, req_a)
    assert exc_reclose.value.status_code == 409

    with pytest.raises(HTTPException) as exc_mutate:
        remediation_api.update_plan_action_status(
            approved_plan.remediation_id,
            actions[1].action_id,
            remediation_api.ActionStatusUpdateRequest(status=ActionStatus.OPEN),
            req_a,
        )
    assert exc_mutate.value.status_code == 409


def test_cross_tenant_verification_and_closure_rejected(closure_db, tmp_path):
    req_a = _make_request("tenant-a")
    req_b = _make_request("tenant-b")

    plan = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    actions = remediation_api.dispatch_remediation_plan(plan.remediation_id, req_a)
    remediation_api.update_plan_action_status(
        plan.remediation_id,
        actions[0].action_id,
        remediation_api.ActionStatusUpdateRequest(status=ActionStatus.RESOLVED),
        req_a,
    )
    proof_path, proof_sha = _write_artifact(tmp_path, "tenant-a-proof.txt", b"tenant-a-only")
    ev = remediation_api.submit_resolution_evidence(
        plan.remediation_id,
        ResolutionEvidenceInput(
            action_id=actions[0].action_id,
            evidence_type="TEST_REPORT",
            description="Tenant A proof",
            artifact_ref=str(proof_path),
            artifact_sha256=proof_sha,
            submitted_by="eng-a",
        ),
        req_a,
    )

    with pytest.raises(HTTPException) as exc_verify:
        remediation_api.verify_plan_evidence(
            plan.remediation_id,
            ev.evidence_id,
            req_b,
            remediation_api.VerifyEvidenceRequest(signoff={"reviewer_id": "attacker"}),
        )
    assert exc_verify.value.status_code == 404

    with pytest.raises(HTTPException) as exc_close:
        remediation_api.close_plan(plan.remediation_id, req_b)
    assert exc_close.value.status_code == 404


def test_failed_closure_leaves_no_partial_plan_status_or_pack(closure_db, monkeypatch):
    req_a = _make_request("tenant-a")
    plan = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    actions = remediation_api.dispatch_remediation_plan(plan.remediation_id, req_a)
    for act in actions:
        remediation_api.update_plan_action_status(
            plan.remediation_id,
            act.action_id,
            remediation_api.ActionStatusUpdateRequest(status=ActionStatus.WAIVED),
            req_a,
        )

    # 1. Fail inside create_evidence_pack() -> plan must stay DISPATCHED, no closure event, no pack
    orig_create_pack = AuditVaultService.create_evidence_pack

    def _failing_create_pack(self, **_kwargs):
        raise RuntimeError("simulated pack creation failure")

    monkeypatch.setattr(AuditVaultService, "create_evidence_pack", _failing_create_pack)
    with pytest.raises(HTTPException) as exc_pack_fail:
        remediation_api.close_plan(plan.remediation_id, req_a)
    assert exc_pack_fail.value.status_code == 500

    plan_after_pack_fail = remediation_api.get_remediation_plan(plan.remediation_id, req_a)
    assert plan_after_pack_fail.review_status == ReviewStatus.DISPATCHED
    assert plan_after_pack_fail.closure_verified is False

    vault = AuditVaultService(session_factory=closure_db)
    assert vault.get_events(tenant_id="tenant-a", workflow_id=plan.remediation_id) == []
    with closure_db() as db:
        assert db.scalars(select(AuditEvidencePack)).all() == []

    # 2. Restore create_evidence_pack, fail on outer commit -> rollback everything cleanly
    monkeypatch.setattr(AuditVaultService, "create_evidence_pack", orig_create_pack)

    class _CommitFailSession:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def commit(self):
            raise RuntimeError("simulated commit failure during closure")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self._inner.close()

    monkeypatch.setattr(
        remediation_store,
        "SessionLocal",
        lambda: _CommitFailSession(closure_db()),
    )
    with pytest.raises(HTTPException) as exc_commit_fail:
        remediation_api.close_plan(plan.remediation_id, req_a)
    assert exc_commit_fail.value.status_code == 500

    monkeypatch.setattr(remediation_store, "SessionLocal", closure_db)
    plan_after_commit_fail = remediation_api.get_remediation_plan(plan.remediation_id, req_a)
    assert plan_after_commit_fail.review_status == ReviewStatus.DISPATCHED
    assert plan_after_commit_fail.closure_verified is False
    assert vault.get_events(tenant_id="tenant-a", workflow_id=plan.remediation_id) == []
    with closure_db() as db:
        assert db.scalars(select(AuditEvidencePack)).all() == []
