"""Focused tests for Phase 3 Task 2B: Remediation REST API Integration."""

from __future__ import annotations

import os
import sys
import types
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import create_engine, event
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


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _make_request(
    tenant_id: str | None = None,
    *,
    state_tenant_id: str | None = None,
) -> Request:
    headers = []
    if tenant_id is not None:
        headers.append((b"x-tenant-id", tenant_id.encode("utf-8")))
    req = Request({"type": "http", "method": "GET", "path": "/", "headers": headers})
    if state_tenant_id is not None:
        req.state.tenant_id = state_tenant_id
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


@pytest.fixture
def sqlite_api(monkeypatch):
    """Wire an isolated SQLite DB (FKs enabled) into team3_remediation.store for API tests."""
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

    try:
        yield TestingSessionLocal
    finally:
        engine.dispose()


def _insert_vault_entry(session_factory, *, entry_id: str, tenant_id: str, workflow_id: str) -> None:
    with session_factory() as db:
        db.add(
            AuditEvidenceEntry(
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
        )
        db.commit()


def test_routes_registered_on_router():
    registered = {
        (tuple(sorted(getattr(route, "methods", ()))), getattr(route, "path", None))
        for route in remediation_api.router.routes
    }
    expected = {
        (("GET",), "/v1/compliance/remediate"),
        (("POST",), "/v1/compliance/remediate/{plan_id}/dispatch"),
        (("GET",), "/v1/compliance/remediate/{plan_id}/actions"),
        (("PATCH",), "/v1/compliance/remediate/{plan_id}/actions/{action_id}"),
        (("POST",), "/v1/compliance/remediate/{plan_id}/evidence"),
        (("GET",), "/v1/compliance/remediate/{plan_id}/evidence"),
    }
    assert expected.issubset(registered)


def test_list_remediation_plans_tenant_scoped_and_filtered(sqlite_api):
    plan_a_low = remediation_api.generate_remediation_plan(
        _make_gap(RiskSeverity.LOW), _make_request(state_tenant_id="tenant-a")
    )
    plan_a_high = remediation_api.generate_remediation_plan(
        _make_gap(RiskSeverity.HIGH), _make_request(state_tenant_id="tenant-a")
    )
    plan_b_low = remediation_api.generate_remediation_plan(
        _make_gap(RiskSeverity.LOW), _make_request(state_tenant_id="tenant-b")
    )

    plans_a = remediation_api.list_remediation_plans(_make_request(state_tenant_id="tenant-a"))
    plans_b = remediation_api.list_remediation_plans(_make_request(state_tenant_id="tenant-b"))

    assert {p.remediation_id for p in plans_a} == {
        plan_a_low.remediation_id,
        plan_a_high.remediation_id,
    }
    assert {p.remediation_id for p in plans_b} == {plan_b_low.remediation_id}

    approved_a = remediation_api.list_remediation_plans(
        _make_request(state_tenant_id="tenant-a"),
        review_status=ReviewStatus.APPROVED,
    )
    assert [p.remediation_id for p in approved_a] == [plan_a_low.remediation_id]

    with pytest.raises(HTTPException) as exc_lim:
        remediation_api.list_remediation_plans(_make_request(state_tenant_id="tenant-a"), limit=0)
    assert exc_lim.value.status_code == 422


def test_dispatch_and_list_actions_and_idempotency(sqlite_api):
    req_a = _make_request(state_tenant_id="tenant-a")

    pending_plan = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.HIGH), req_a)
    with pytest.raises(HTTPException) as exc_pending:
        remediation_api.dispatch_remediation_plan(pending_plan.remediation_id, req_a)
    assert exc_pending.value.status_code == 409

    approved_plan = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    first_dispatch = remediation_api.dispatch_remediation_plan(approved_plan.remediation_id, req_a)
    second_dispatch = remediation_api.dispatch_remediation_plan(approved_plan.remediation_id, req_a)

    assert len(first_dispatch) >= 5
    assert [a.action_id for a in second_dispatch] == [a.action_id for a in first_dispatch]

    listed_actions = remediation_api.list_plan_actions(approved_plan.remediation_id, req_a)
    assert [a.action_id for a in listed_actions] == [a.action_id for a in first_dispatch]

    plan_after = remediation_api.get_remediation_plan(approved_plan.remediation_id, req_a)
    assert plan_after.review_status == ReviewStatus.DISPATCHED

    with pytest.raises(HTTPException) as exc_missing:
        remediation_api.dispatch_remediation_plan("REM-DOES-NOT-EXIST", req_a)
    assert exc_missing.value.status_code == 404


def test_patch_action_status_validation_and_plan_scoping(sqlite_api):
    req_a = _make_request(state_tenant_id="tenant-a")
    plan_one = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    plan_two = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)

    actions_one = remediation_api.dispatch_remediation_plan(plan_one.remediation_id, req_a)
    remediation_api.dispatch_remediation_plan(plan_two.remediation_id, req_a)
    target = actions_one[0]

    # Invalid enum rejected by schema and FastAPI PATCH body validator
    with pytest.raises(ValidationError):
        remediation_api.ActionStatusUpdateRequest(status="INVALID_STATE")

    patch_route = next(
        r
        for r in remediation_api.router.routes
        if getattr(r, "path", None) == "/v1/compliance/remediate/{plan_id}/actions/{action_id}"
    )
    body_field = patch_route.dependant.body_params[0]
    _, errors = body_field.validate({"status": "INVALID_STATE"}, {}, loc=("body",))
    assert errors

    # Invalid workflow state transition (OPEN -> VERIFIED) returns 409
    with pytest.raises(HTTPException) as exc_trans:
        remediation_api.update_plan_action_status(
            plan_one.remediation_id,
            target.action_id,
            remediation_api.ActionStatusUpdateRequest(status=ActionStatus.VERIFIED),
            req_a,
        )
    assert exc_trans.value.status_code == 409

    # Wrong plan_id in URL cannot modify action from plan_one
    with pytest.raises(HTTPException) as exc_wrong_plan:
        remediation_api.update_plan_action_status(
            plan_two.remediation_id,
            target.action_id,
            remediation_api.ActionStatusUpdateRequest(status=ActionStatus.IN_PROGRESS),
            req_a,
        )
    assert exc_wrong_plan.value.status_code == 409

    updated = remediation_api.update_plan_action_status(
        plan_one.remediation_id,
        target.action_id,
        remediation_api.ActionStatusUpdateRequest(
            status=ActionStatus.IN_PROGRESS,
            external_ref="JIRA-4421",
        ),
        req_a,
    )
    assert updated.status == ActionStatus.IN_PROGRESS
    assert updated.external_ref == "JIRA-4421"


def test_submit_and_list_evidence_and_isolation(sqlite_api):
    req_a = _make_request(state_tenant_id="tenant-a")
    req_b = _make_request(state_tenant_id="tenant-b")

    plan_a = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    plan_a_other = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    plan_b = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_b)

    actions_a = remediation_api.dispatch_remediation_plan(plan_a.remediation_id, req_a)
    remediation_api.dispatch_remediation_plan(plan_a_other.remediation_id, req_a)
    actions_b = remediation_api.dispatch_remediation_plan(plan_b.remediation_id, req_b)

    _insert_vault_entry(sqlite_api, entry_id="AEV-OWN", tenant_id="tenant-a", workflow_id="wf-a")
    _insert_vault_entry(sqlite_api, entry_id="AEV-OTHER", tenant_id="tenant-b", workflow_id="wf-b")

    ev_input = ResolutionEvidenceInput(
        action_id=actions_a[0].action_id,
        evidence_type="CONFIG_SNAPSHOT",
        description="Enabled KMS quarterly key rotation policy",
        artifact_ref="s3://evidence/kms-rotation.json",
        artifact_sha256="ABCDEF0123456789" * 4,
        submitted_by="sec-ops",
    )

    saved = remediation_api.submit_resolution_evidence(
        plan_a.remediation_id,
        ev_input,
        req_a,
        vault_entry_id="AEV-OWN",
    )
    assert saved.tenant_id == "tenant-a"
    assert saved.remediation_id == plan_a.remediation_id
    assert saved.action_id == actions_a[0].action_id
    assert saved.verification_verdict == EvidenceVerificationVerdict.PENDING
    assert saved.artifact_sha256 == ("abcdef0123456789" * 4)
    assert saved.vault_entry_id == "AEV-OWN"

    # Evidence listing is strictly scoped to plan & tenant
    listed_a = remediation_api.list_plan_evidence(plan_a.remediation_id, req_a)
    assert [e.evidence_id for e in listed_a] == [saved.evidence_id]
    assert remediation_api.list_plan_evidence(plan_a_other.remediation_id, req_a) == []
    assert remediation_api.list_plan_evidence(plan_b.remediation_id, req_b) == []

    # Action from another plan rejected
    with pytest.raises(HTTPException) as exc_cross_plan:
        remediation_api.submit_resolution_evidence(
            plan_a_other.remediation_id,
            ev_input,
            req_a,
        )
    assert exc_cross_plan.value.status_code == 409

    # Vault entry from another tenant rejected (404, no existence leak)
    with pytest.raises(HTTPException) as exc_vault:
        remediation_api.submit_resolution_evidence(
            plan_a.remediation_id,
            ev_input,
            req_a,
            vault_entry_id="AEV-OTHER",
        )
    assert exc_vault.value.status_code == 404
    assert actions_b[0].tenant_id == "tenant-b"


def test_cross_tenant_rejection_and_request_context_precedence(sqlite_api):
    req_a = _make_request(state_tenant_id="tenant-a")
    req_b = _make_request(state_tenant_id="tenant-b")

    plan_a = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)
    actions_a = remediation_api.dispatch_remediation_plan(plan_a.remediation_id, req_a)

    # Cross-tenant dispatch, list actions, patch action, submit evidence, list evidence -> 404
    with pytest.raises(HTTPException) as exc_dispatch:
        remediation_api.dispatch_remediation_plan(plan_a.remediation_id, req_b)
    assert exc_dispatch.value.status_code == 404

    with pytest.raises(HTTPException) as exc_actions:
        remediation_api.list_plan_actions(plan_a.remediation_id, req_b)
    assert exc_actions.value.status_code == 404

    with pytest.raises(HTTPException) as exc_patch:
        remediation_api.update_plan_action_status(
            plan_a.remediation_id,
            actions_a[0].action_id,
            remediation_api.ActionStatusUpdateRequest(status=ActionStatus.IN_PROGRESS),
            req_b,
        )
    assert exc_patch.value.status_code == 404

    ev_input = ResolutionEvidenceInput(
        action_id=actions_a[0].action_id,
        evidence_type="TICKET_CLOSURE",
        description="Cross tenant evidence test",
        artifact_ref="s3://evidence/x.pdf",
        artifact_sha256="1" * 64,
        submitted_by="intruder",
    )
    with pytest.raises(HTTPException) as exc_ev_post:
        remediation_api.submit_resolution_evidence(plan_a.remediation_id, ev_input, req_b)
    assert exc_ev_post.value.status_code == 404

    with pytest.raises(HTTPException) as exc_ev_get:
        remediation_api.list_plan_evidence(plan_a.remediation_id, req_b)
    assert exc_ev_get.value.status_code == 404

    # Tenant identity comes from authenticated request.state.tenant_id, ignoring body & mismatched header
    evidence_route = next(
        r
        for r in remediation_api.router.routes
        if getattr(r, "path", None) == "/v1/compliance/remediate/{plan_id}/evidence"
        and "POST" in getattr(r, "methods", set())
    )
    body_field = evidence_route.dependant.body_params[0]
    parsed_evidence, errors = body_field.validate(
        {
            "action_id": actions_a[0].action_id,
            "evidence_type": "ATTESTATION",
            "description": "Spoofed tenant_id in body must be ignored",
            "artifact_ref": "s3://evidence/attestation.pdf",
            "artifact_sha256": "2" * 64,
            "submitted_by": "sec-lead",
            "tenant_id": "tenant-b",
        },
        {},
        loc=("body",),
    )
    assert not errors
    spoofed_req = _make_request(tenant_id="tenant-b", state_tenant_id="tenant-a")
    saved = remediation_api.submit_resolution_evidence(
        plan_a.remediation_id,
        parsed_evidence,
        spoofed_req,
    )
    assert saved.tenant_id == "tenant-a"

    # Missing or blank authenticated tenant context fails closed with 401 (even if X-Tenant-ID is present)
    with pytest.raises(HTTPException) as exc_missing:
        remediation_api.list_remediation_plans(_make_request(tenant_id="tenant-a", state_tenant_id=None))
    assert exc_missing.value.status_code == 401

    with pytest.raises(HTTPException) as exc_blank:
        remediation_api.list_remediation_plans(_make_request(state_tenant_id="   "))
    assert exc_blank.value.status_code == 401


def test_internal_database_errors_are_sanitized(sqlite_api, monkeypatch):
    req_a = _make_request(state_tenant_id="tenant-a")
    plan_a = remediation_api.generate_remediation_plan(_make_gap(RiskSeverity.LOW), req_a)

    def _broken_session():
        raise RuntimeError("psycopg: password=secret_db_pw host=10.0.0.5")

    monkeypatch.setattr(remediation_store, "SessionLocal", _broken_session)

    for call in (
        lambda: remediation_api.list_remediation_plans(req_a),
        lambda: remediation_api.dispatch_remediation_plan(plan_a.remediation_id, req_a),
        lambda: remediation_api.list_plan_actions(plan_a.remediation_id, req_a),
        lambda: remediation_api.update_plan_action_status(
            plan_a.remediation_id,
            "ACT-1",
            remediation_api.ActionStatusUpdateRequest(status=ActionStatus.IN_PROGRESS),
            req_a,
        ),
        lambda: remediation_api.submit_resolution_evidence(
            plan_a.remediation_id,
            ResolutionEvidenceInput(
                action_id="ACT-1",
                evidence_type="TEST",
                description="desc",
                artifact_ref="ref",
                artifact_sha256="3" * 64,
                submitted_by="user",
            ),
            req_a,
        ),
        lambda: remediation_api.list_plan_evidence(plan_a.remediation_id, req_a),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 500
        assert exc.value.detail == "Internal server error."
        assert "secret_db_pw" not in str(exc.value.detail)
