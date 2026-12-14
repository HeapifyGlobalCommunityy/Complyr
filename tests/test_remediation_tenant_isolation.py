"""End-to-end tenant isolation and authentication integration tests (Scenarios A-F).

Exercises the real API-key authentication middleware (`authenticate_scoped_request`),
route-to-scope authorization (`app.authorization`), remediation API router,
persistence store, and Audit Evidence Vault together against an isolated SQLite DB.
"""
from __future__ import annotations

import hashlib
import os
import sys
import types
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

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


from app import auth_middleware  # noqa: E402
from app.audit_vault import AuditVaultService  # noqa: E402
from app.auth import create_tenant_key  # noqa: E402
from app.models import (  # noqa: E402
    APIKey,
    AuditEvidenceEntry,
    AuditEvidencePack,
    RemediationActionRecord,
    RemediationDecisionRecord,
    RemediationPlanRecord,
    RemediationResolutionEvidenceRecord,
    TenantOrganization,
)
from team3_remediation import api as remediation_api  # noqa: E402
from team3_remediation import store as remediation_store  # noqa: E402
from team3_remediation.schemas import RiskSeverity  # noqa: E402


def _gap_payload(severity: RiskSeverity = RiskSeverity.HIGH) -> dict:
    return {
        "impact_id": f"IMP-{uuid.uuid4().hex[:8].upper()}",
        "regulation_source": "RBI Digital Lending Directions 2025",
        "clause_id": "Clause 4.2",
        "clause_text": "All borrower data must remain localized in India.",
        "citations": ["rbi:dld:2025#clause-4.2"],
        "nbfc_layer": "middle_layer",
        "impacted_product": "personal_loan_dla",
        "impacted_journey": "onboarding",
        "impacted_vendor": "VendorKMS",
        "impacted_components": ["consent_screen", "kms_service"],
        "gap_description": "LSP stores borrower telemetry outside India.",
        "risk_severity": severity.value,
        "compliance_deadline": "2026-12-31",
        "verification_confidence": 0.95 if severity == RiskSeverity.HIGH else 0.90,
    }


@pytest.fixture
def isolated_env(monkeypatch):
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

    for tbl in (
        TenantOrganization.__table__,
        APIKey.__table__,
        RemediationPlanRecord.__table__,
        RemediationDecisionRecord.__table__,
        AuditEvidenceEntry.__table__,
        AuditEvidencePack.__table__,
        RemediationActionRecord.__table__,
        RemediationResolutionEvidenceRecord.__table__,
    ):
        tbl.create(bind=engine)

    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    monkeypatch.setattr(auth_middleware, "SessionLocal", TestingSession)
    monkeypatch.setattr(remediation_store, "SessionLocal", TestingSession)
    monkeypatch.setattr(remediation_store, "RemediationPlanRecord", RemediationPlanRecord)
    monkeypatch.setattr(remediation_store, "RemediationDecisionRecord", RemediationDecisionRecord)
    monkeypatch.setattr(remediation_store, "RemediationActionRecord", RemediationActionRecord)
    monkeypatch.setattr(
        remediation_store, "RemediationResolutionEvidenceRecord", RemediationResolutionEvidenceRecord
    )
    monkeypatch.setattr(remediation_store, "AuditEvidenceEntry", AuditEvidenceEntry)
    monkeypatch.setattr(
        remediation_store,
        "AuditVaultService",
        lambda session_factory=None: AuditVaultService(session_factory=session_factory or TestingSession),
    )

    with TestingSession() as session:
        key_a = create_tenant_key(
            session,
            tenant_id="tenant-a",
            tenant_name="Alpha NBFC",
            key_name="alpha-rw",
            scopes=("remediation:read", "remediation:write"),
        )
        key_b = create_tenant_key(
            session,
            tenant_id="tenant-b",
            tenant_name="Beta NBFC",
            key_name="beta-rw",
            scopes=("remediation:read", "remediation:write"),
        )
        key_a_ro = create_tenant_key(
            session,
            tenant_id="tenant-a",
            tenant_name="Alpha NBFC",
            key_name="alpha-ro",
            scopes=("remediation:read",),
        )
        key_other_scope = create_tenant_key(
            session,
            tenant_id="tenant-a",
            tenant_name="Alpha NBFC",
            key_name="alpha-docs",
            scopes=("documents:read",),
        )

    client = TestClient(remediation_api.app)
    vault = AuditVaultService(session_factory=TestingSession)
    try:
        yield {
            "client": client,
            "session_factory": TestingSession,
            "vault": vault,
            "headers_a": {"Authorization": f"Bearer {key_a}"},
            "headers_b": {"Authorization": f"Bearer {key_b}"},
            "headers_a_ro": {"Authorization": f"Bearer {key_a_ro}"},
            "headers_other_scope": {"Authorization": f"Bearer {key_other_scope}"},
        }
    finally:
        engine.dispose()


def test_scenario_a_audit_evidence_isolation(isolated_env, tmp_path: Path):
    client = isolated_env["client"]
    vault = isolated_env["vault"]
    headers_a = isolated_env["headers_a"]
    headers_b = isolated_env["headers_b"]

    # Tenant A creates an audit vault record and a dispatched plan + resolution evidence record.
    vault_entry = vault.record_event(
        tenant_id="tenant-a",
        workflow_id="wf-isolation-1",
        event_type="audit.evidence_attached",
        payload={"artifact": "tenant-a-secret"},
        artifact_ref="s3://tenant-a/secret.pdf",
        artifact_sha256="a" * 64,
    )
    assert len(vault.get_events(tenant_id="tenant-a", workflow_id="wf-isolation-1")) == 1
    assert vault.get_events(tenant_id="tenant-b", workflow_id="wf-isolation-1") == []
    assert vault.get_events(tenant_id="tenant-b", subject_id=vault_entry["subject_id"]) == []

    create_resp = client.post("/v1/compliance/remediate", json=_gap_payload(RiskSeverity.LOW), headers=headers_a)
    assert create_resp.status_code == 200
    plan_id = create_resp.json()["remediation_id"]

    dispatch_resp = client.post(f"/v1/compliance/remediate/{plan_id}/dispatch", headers=headers_a)
    assert dispatch_resp.status_code == 200
    action_id = dispatch_resp.json()[0]["action_id"]

    proof_file = tmp_path / "proof.txt"
    proof_bytes = b"tenant-a-evidence-bytes"
    proof_file.write_bytes(proof_bytes)
    proof_sha = hashlib.sha256(proof_bytes).hexdigest()

    ev_resp = client.post(
        f"/v1/compliance/remediate/{plan_id}/evidence",
        json={
            "action_id": action_id,
            "evidence_type": "TEST_REPORT",
            "description": "Tenant A compliance evidence",
            "artifact_ref": str(proof_file),
            "artifact_sha256": proof_sha,
            "submitted_by": "eng-a",
        },
        headers=headers_a,
    )
    assert ev_resp.status_code == 200

    # Tenant A can retrieve its evidence; Tenant B gets 404 (no existence leak).
    assert len(client.get(f"/v1/compliance/remediate/{plan_id}/evidence", headers=headers_a).json()) == 1
    cross_get = client.get(f"/v1/compliance/remediate/{plan_id}/evidence", headers=headers_b)
    assert cross_get.status_code == 404
    assert "tenant-a" not in cross_get.text


def test_scenario_b_remediation_plan_retrieval_isolation(isolated_env):
    client = isolated_env["client"]
    headers_a = isolated_env["headers_a"]
    headers_b = isolated_env["headers_b"]

    create_resp = client.post("/v1/compliance/remediate", json=_gap_payload(RiskSeverity.HIGH), headers=headers_a)
    assert create_resp.status_code == 200
    plan_id = create_resp.json()["remediation_id"]

    assert client.get(f"/v1/compliance/remediate/{plan_id}", headers=headers_a).status_code == 200
    cross = client.get(f"/v1/compliance/remediate/{plan_id}", headers=headers_b)
    assert cross.status_code == 404

    # Even if Tenant B spoofs X-Tenant-ID: tenant-a, request.state.tenant_id wins.
    spoof = client.get(
        f"/v1/compliance/remediate/{plan_id}",
        headers={**headers_b, "X-Tenant-ID": "tenant-a"},
    )
    assert spoof.status_code == 404

    list_b = client.get("/v1/compliance/remediate", headers=headers_b)
    assert list_b.status_code == 200
    assert all(p["remediation_id"] != plan_id for p in list_b.json())


def test_scenario_c_cross_tenant_approval_rejected_without_persisting_decision(isolated_env):
    client = isolated_env["client"]
    TestingSession = isolated_env["session_factory"]
    headers_a = isolated_env["headers_a"]
    headers_b = isolated_env["headers_b"]

    create_resp = client.post("/v1/compliance/remediate", json=_gap_payload(RiskSeverity.HIGH), headers=headers_a)
    assert create_resp.status_code == 200
    plan_id = create_resp.json()["remediation_id"]

    cross_approve = client.post(
        f"/v1/compliance/remediate/{plan_id}/approve",
        json={
            "reviewer_name": "Attacker",
            "reviewer_role": "GENERAL_COUNSEL",
            "decision": "APPROVED",
            "comments": "Unauthorized cross-tenant sign-off",
        },
        headers=headers_b,
    )
    assert cross_approve.status_code == 404

    with TestingSession() as session:
        decisions = session.scalars(
            select(RemediationDecisionRecord).where(RemediationDecisionRecord.remediation_id == plan_id)
        ).all()
        assert decisions == []
        plan_row = session.scalar(
            select(RemediationPlanRecord).where(RemediationPlanRecord.remediation_id == plan_id)
        )
        assert plan_row.review_status == "PENDING_APPROVAL"


def test_scenario_d_dossier_and_evidence_pack_isolation(isolated_env, tmp_path: Path):
    client = isolated_env["client"]
    vault = isolated_env["vault"]
    headers_a = isolated_env["headers_a"]
    headers_b = isolated_env["headers_b"]

    create_resp = client.post("/v1/compliance/remediate", json=_gap_payload(RiskSeverity.LOW), headers=headers_a)
    plan_id = create_resp.json()["remediation_id"]
    actions = client.post(f"/v1/compliance/remediate/{plan_id}/dispatch", headers=headers_a).json()

    proof_file = tmp_path / "dossier-proof.txt"
    proof_bytes = b"verified-control-proof"
    proof_file.write_bytes(proof_bytes)
    proof_sha = hashlib.sha256(proof_bytes).hexdigest()

    for idx, act in enumerate(actions):
        if idx == 0:
            client.patch(
                f"/v1/compliance/remediate/{plan_id}/actions/{act['action_id']}",
                json={"status": "RESOLVED"},
                headers=headers_a,
            )
            ev = client.post(
                f"/v1/compliance/remediate/{plan_id}/evidence",
                json={
                    "action_id": act["action_id"],
                    "evidence_type": "TEST_REPORT",
                    "description": "Control verified",
                    "artifact_ref": str(proof_file),
                    "artifact_sha256": proof_sha,
                    "submitted_by": "eng-a",
                },
                headers=headers_a,
            ).json()
            verify = client.post(
                f"/v1/compliance/remediate/{plan_id}/evidence/{ev['evidence_id']}/verify",
                json={"signoff": {"reviewer_id": "ciso-a", "reviewer_role": "CISO"}},
                headers=headers_a,
            )
            assert verify.status_code == 200
        else:
            client.patch(
                f"/v1/compliance/remediate/{plan_id}/actions/{act['action_id']}",
                json={"status": "WAIVED"},
                headers=headers_a,
            )

    close_resp = client.post(
        f"/v1/compliance/remediate/{plan_id}/close",
        json={"closed_by": "cco-a", "actor_role": "HEAD_OF_COMPLIANCE"},
        headers=headers_a,
    )
    assert close_resp.status_code == 200
    pack_id = close_resp.json()["pack_id"]

    dossier_a = client.get(f"/v1/compliance/remediate/{plan_id}/dossier", headers=headers_a)
    assert dossier_a.status_code == 200
    assert plan_id in dossier_a.text

    dossier_b = client.get(f"/v1/compliance/remediate/{plan_id}/dossier", headers=headers_b)
    assert dossier_b.status_code == 404
    assert dossier_b.json() == {"detail": f"Plan '{plan_id}' not found."}
    assert "Complyr Compliance Remediation Dossier" not in dossier_b.text
    assert "VendorKMS" not in dossier_b.text
    assert "verified-control-proof" not in dossier_b.text

    assert vault.get_evidence_pack(pack_id, tenant_id="tenant-a") is not None
    assert vault.get_evidence_pack(pack_id, tenant_id="tenant-b") is None
    cross_verify = vault.verify_pack(pack_id, tenant_id="tenant-b")
    assert cross_verify["valid"] is False
    assert cross_verify["errors"] == [{"issue": "PACK_NOT_FOUND"}]


def test_scenario_e_cross_tenant_update_and_overwrite_rejected(isolated_env, tmp_path: Path):
    client = isolated_env["client"]
    headers_a = isolated_env["headers_a"]
    headers_b = isolated_env["headers_b"]

    plan_a_dict = client.post(
        "/v1/compliance/remediate", json=_gap_payload(RiskSeverity.LOW), headers=headers_a
    ).json()
    plan_id = plan_a_dict["remediation_id"]
    actions_a = client.post(f"/v1/compliance/remediate/{plan_id}/dispatch", headers=headers_a).json()
    action_id = actions_a[0]["action_id"]

    # Tenant B tries to patch Tenant A's action, verify non-existent/foreign evidence, or close Tenant A's plan.
    patch_b = client.patch(
        f"/v1/compliance/remediate/{plan_id}/actions/{action_id}",
        json={"status": "WAIVED", "external_ref": "HIJACK-1"},
        headers=headers_b,
    )
    assert patch_b.status_code == 404

    close_b = client.post(f"/v1/compliance/remediate/{plan_id}/close", headers=headers_b)
    assert close_b.status_code == 404

    # Tenant B tries to overwrite Tenant A's plan via store ID collision.
    plan_a_model = remediation_store.get_plan(plan_id, tenant_id="tenant-a")
    mutated = plan_a_model.model_copy(update={"summary": "OVERWRITTEN_BY_TENANT_B"})
    with pytest.raises(PermissionError):
        remediation_store.save_plan(mutated, tenant_id="tenant-b")

    # Tenant A's original plan and action remain unchanged.
    persisted_plan = client.get(f"/v1/compliance/remediate/{plan_id}", headers=headers_a).json()
    assert persisted_plan["summary"] == plan_a_dict["summary"]
    persisted_actions = client.get(f"/v1/compliance/remediate/{plan_id}/actions", headers=headers_a).json()
    assert persisted_actions[0]["status"] == "OPEN"
    assert persisted_actions[0]["external_ref"] is None


def test_scenario_f_unauthenticated_and_wrong_scope_requests_rejected(isolated_env):
    client = isolated_env["client"]
    headers_a = isolated_env["headers_a"]
    headers_a_ro = isolated_env["headers_a_ro"]
    headers_other_scope = isolated_env["headers_other_scope"]

    plan_id = client.post(
        "/v1/compliance/remediate", json=_gap_payload(RiskSeverity.HIGH), headers=headers_a
    ).json()["remediation_id"]

    # Unauthenticated requests (even with X-Tenant-ID header) are rejected with 401.
    for method, path in (
        ("GET", "/v1/compliance/remediate"),
        ("POST", "/v1/compliance/remediate"),
        ("GET", f"/v1/compliance/remediate/{plan_id}"),
        ("POST", f"/v1/compliance/remediate/{plan_id}/approve"),
        ("GET", f"/v1/compliance/remediate/{plan_id}/dossier"),
        ("POST", f"/v1/compliance/remediate/{plan_id}/dispatch"),
        ("GET", f"/v1/compliance/remediate/{plan_id}/actions"),
        ("PATCH", f"/v1/compliance/remediate/{plan_id}/actions/ACT-1"),
        ("POST", f"/v1/compliance/remediate/{plan_id}/evidence"),
        ("GET", f"/v1/compliance/remediate/{plan_id}/evidence"),
        ("POST", f"/v1/compliance/remediate/{plan_id}/evidence/EVID-1/verify"),
        ("POST", f"/v1/compliance/remediate/{plan_id}/close"),
    ):
        resp_no_auth = client.request(method, path)
        assert resp_no_auth.status_code == 401
        resp_spoof_header = client.request(method, path, headers={"X-Tenant-ID": "tenant-a"})
        assert resp_spoof_header.status_code == 401
        resp_bad_bearer = client.request(method, path, headers={"Authorization": "Bearer cmp_live_fake.invalid"})
        assert resp_bad_bearer.status_code == 401

    # Read-only remediation key can read but cannot write (403).
    assert client.get(f"/v1/compliance/remediate/{plan_id}", headers=headers_a_ro).status_code == 200
    assert client.post("/v1/compliance/remediate", json=_gap_payload(), headers=headers_a_ro).status_code == 403
    assert client.post(f"/v1/compliance/remediate/{plan_id}/dispatch", headers=headers_a_ro).status_code == 403
    assert client.patch(
        f"/v1/compliance/remediate/{plan_id}/actions/ACT-1",
        json={"status": "IN_PROGRESS"},
        headers=headers_a_ro,
    ).status_code == 403

    # Non-remediation scope key cannot read or write remediation routes (403).
    assert client.get(f"/v1/compliance/remediate/{plan_id}", headers=headers_other_scope).status_code == 403

    # Unknown protected endpoint fails closed (403).
    assert client.get("/v1/compliance/unknown", headers=headers_a).status_code == 403
