"""Tests for Phase 3 Task 1 database models and Alembic migration 0003."""
from __future__ import annotations

import importlib.util
import os
import sys
import types
from datetime import date, datetime, timezone
from pathlib import Path

try:
    import psycopg  # noqa: F401
except ImportError:
    os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

try:
    from alembic import command as _alembic_cmd  # noqa: F401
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

import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, delete, event
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.audit_vault import AuditVaultService
from app.models import (
    AuditEvidenceEntry,
    RemediationActionRecord,
    RemediationPlanRecord,
    RemediationResolutionEvidenceRecord,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "JSON"


@compiles(TSVECTOR, "sqlite")
def _compile_tsvector_sqlite(type_, compiler, **kw):
    return "TEXT"


@pytest.fixture
def phase3_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_conn, _conn_rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    RemediationPlanRecord.__table__.create(engine)
    AuditEvidenceEntry.__table__.create(engine)
    RemediationActionRecord.__table__.create(engine)
    RemediationResolutionEvidenceRecord.__table__.create(engine)

    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return session_factory


def test_remediation_action_and_evidence_models_and_constraints(phase3_db):
    session_factory = phase3_db
    vault = AuditVaultService(session_factory=session_factory)
    vault_entry = vault.record_event(
        tenant_id="tenant-a",
        workflow_id="REM-1001",
        event_type="remediation.evidence_submitted",
        payload={"action_id": "ACT-1"},
        artifact_ref="s3://evidence/pr-42.json",
        artifact_sha256="b" * 64,
    )

    now = datetime.now(timezone.utc)
    with session_factory() as session:
        plan = RemediationPlanRecord(
            remediation_id="REM-1001",
            impact_id="IMP-1",
            tenant_id="tenant-a",
            review_status="DISPATCHED",
            human_review_required=True,
            audit_hash="a" * 64,
            plan_json={"remediation_id": "REM-1001"},
            created_at=now,
            updated_at=now,
        )
        session.add(plan)
        session.flush()

        action = RemediationActionRecord(
            action_id="ACT-1",
            remediation_id="REM-1001",
            tenant_id="tenant-a",
            artifact_type="ticket",
            artifact_key="TIK-01",
            title="Implement V-CIP geotagging",
            owner_role="Lead Mobile Engineer",
            status="OPEN",
            external_ref="KYC-101",
            due_date=date(2026, 12, 31),
            created_at=now,
            updated_at=now,
        )
        session.add(action)
        session.flush()

        evidence = RemediationResolutionEvidenceRecord(
            evidence_id="EVID-1",
            remediation_id="REM-1001",
            action_id="ACT-1",
            tenant_id="tenant-a",
            evidence_type="TICKET_COMPLETION",
            description="Verified GPS capture on Android 14+",
            artifact_ref="s3://evidence/pr-42.json",
            artifact_sha256="b" * 64,
            submitted_by="eng-lead",
            submitted_at=now,
            verification_verdict="VERIFIED",
            verification_issues=[],
            vault_entry_id=vault_entry["entry_id"],
        )
        session.add(evidence)
        session.commit()

        loaded_plan = session.get(RemediationPlanRecord, "REM-1001")
        assert len(loaded_plan.actions) == 1
        assert len(loaded_plan.evidence_items) == 1
        assert loaded_plan.actions[0].evidence_items[0].vault_entry_id == vault_entry["entry_id"]

    # Unique constraint on (remediation_id, artifact_type, artifact_key)
    with session_factory() as session:
        dup_action = RemediationActionRecord(
            action_id="ACT-DUP",
            remediation_id="REM-1001",
            tenant_id="tenant-a",
            artifact_type="ticket",
            artifact_key="TIK-01",
            title="Duplicate ticket action",
            status="OPEN",
            created_at=now,
            updated_at=now,
        )
        session.add(dup_action)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # FK enforcement on invalid action_id / remediation_id
    with session_factory() as session:
        bad_ev = RemediationResolutionEvidenceRecord(
            evidence_id="EVID-BAD",
            remediation_id="REM-1001",
            action_id="ACT-DOES-NOT-EXIST",
            tenant_id="tenant-a",
            evidence_type="TEST",
            description="Missing action",
            artifact_ref="ref",
            artifact_sha256="c" * 64,
            submitted_by="u1",
            submitted_at=now,
            verification_verdict="PENDING",
            verification_issues=[],
        )
        session.add(bad_ev)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_alembic_migration_0006_structure_and_parity(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    mig_path = root / "alembic" / "versions" / "0006_remediation_actions_and_evidence.py"
    spec = importlib.util.spec_from_file_location("mig_0006", mig_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.revision == "0006_remediation_actions_and_evidence"
    assert mod.down_revision == "0005_audit_vault_and_remediation_closure"

    created_tables = {}
    created_indexes = []
    dropped_tables = []
    existing_state = {"tables": {"remediation_plans", "audit_evidence_entries"}}

    class _FakeOp:
        @staticmethod
        def create_table(name, *items):
            cols = [item for item in items if isinstance(item, sa.Column)]
            constraints = [item for item in items if isinstance(item, sa.UniqueConstraint)]
            created_tables[name] = {"columns": cols, "constraints": constraints}
            existing_state["tables"].add(name)

        @staticmethod
        def create_index(name, table_name, columns):
            created_indexes.append((name, table_name, list(columns)))

        @staticmethod
        def drop_table(name):
            dropped_tables.append(name)
            existing_state["tables"].discard(name)

    monkeypatch.setattr(mod, "op", _FakeOp)
    monkeypatch.setattr(mod, "_existing_tables", lambda: set(existing_state["tables"]))

    mod.upgrade()

    assert set(created_tables.keys()) == {"remediation_actions", "remediation_resolution_evidence"}
    assert {col.name for col in created_tables["remediation_actions"]["columns"]} == set(
        RemediationActionRecord.__table__.columns.keys()
    )
    assert {col.name for col in created_tables["remediation_resolution_evidence"]["columns"]} == set(
        RemediationResolutionEvidenceRecord.__table__.columns.keys()
    )
    assert any(
        c.name == "uq_remediation_action_item"
        for c in created_tables["remediation_actions"]["constraints"]
    )
    assert any(idx[1] == "remediation_actions" for idx in created_indexes)
    assert any(idx[1] == "remediation_resolution_evidence" for idx in created_indexes)

    mod.downgrade()
    assert dropped_tables == ["remediation_resolution_evidence", "remediation_actions"]


def test_remediation_fk_errors_and_delete_behaviors(phase3_db):
    session_factory = phase3_db
    vault = AuditVaultService(session_factory=session_factory)
    vault_entry = vault.record_event(
        tenant_id="tenant-a",
        workflow_id="REM-2001",
        event_type="remediation.evidence_submitted",
        payload={"action_id": "ACT-2001"},
        artifact_ref="s3://evidence/doc.pdf",
        artifact_sha256="d" * 64,
    )
    now = datetime.now(timezone.utc)

    with session_factory() as session:
        session.add(
            RemediationPlanRecord(
                remediation_id="REM-2001",
                impact_id="IMP-2001",
                tenant_id="tenant-a",
                review_status="DISPATCHED",
                human_review_required=True,
                audit_hash="a" * 64,
                plan_json={"remediation_id": "REM-2001"},
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            RemediationActionRecord(
                action_id="ACT-2001",
                remediation_id="REM-2001",
                tenant_id="tenant-a",
                artifact_type="control",
                artifact_key="CTRL-01",
                title="Enable V-CIP geotag check",
                status="OPEN",
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            RemediationResolutionEvidenceRecord(
                evidence_id="EVID-2001",
                remediation_id="REM-2001",
                action_id="ACT-2001",
                tenant_id="tenant-a",
                evidence_type="CONTROL_LOG",
                description="Control log proof",
                artifact_ref="s3://evidence/doc.pdf",
                artifact_sha256="d" * 64,
                submitted_by="compliance-lead",
                submitted_at=now,
                verification_verdict="VERIFIED",
                verification_issues=[],
                vault_entry_id=vault_entry["entry_id"],
            )
        )
        session.commit()

    # 1. Invalid remediation_id FK on RemediationActionRecord
    with session_factory() as session:
        session.add(
            RemediationActionRecord(
                action_id="ACT-BAD-PLAN",
                remediation_id="REM-MISSING",
                tenant_id="tenant-a",
                artifact_type="ticket",
                artifact_key="TIK-99",
                title="Invalid plan",
                status="OPEN",
                created_at=now,
                updated_at=now,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # 2. Invalid remediation_id FK on RemediationResolutionEvidenceRecord
    with session_factory() as session:
        session.add(
            RemediationResolutionEvidenceRecord(
                evidence_id="EVID-BAD-PLAN",
                remediation_id="REM-MISSING",
                action_id="ACT-2001",
                tenant_id="tenant-a",
                evidence_type="TEST",
                description="Missing plan",
                artifact_ref="ref",
                artifact_sha256="e" * 64,
                submitted_by="u1",
                submitted_at=now,
                verification_verdict="PENDING",
                verification_issues=[],
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # 3. Invalid vault_entry_id FK on RemediationResolutionEvidenceRecord
    with session_factory() as session:
        session.add(
            RemediationResolutionEvidenceRecord(
                evidence_id="EVID-BAD-VAULT",
                remediation_id="REM-2001",
                action_id="ACT-2001",
                tenant_id="tenant-a",
                evidence_type="TEST",
                description="Missing vault entry",
                artifact_ref="ref",
                artifact_sha256="e" * 64,
                submitted_by="u1",
                submitted_at=now,
                verification_verdict="PENDING",
                verification_issues=[],
                vault_entry_id="AEV-DOES-NOT-EXIST",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # 4. Deleting AuditEvidenceEntry sets vault_entry_id to NULL (ON DELETE SET NULL)
    with session_factory() as session:
        session.execute(
            delete(AuditEvidenceEntry).where(AuditEvidenceEntry.entry_id == vault_entry["entry_id"])
        )
        session.commit()

    with session_factory() as session:
        ev = session.get(RemediationResolutionEvidenceRecord, "EVID-2001")
        assert ev is not None
        assert ev.vault_entry_id is None

    # 5. Deleting RemediationActionRecord cascades to delete its evidence rows (ON DELETE CASCADE)
    with session_factory() as session:
        session.execute(
            delete(RemediationActionRecord).where(RemediationActionRecord.action_id == "ACT-2001")
        )
        session.commit()

    with session_factory() as session:
        assert session.get(RemediationActionRecord, "ACT-2001") is None
        assert session.get(RemediationResolutionEvidenceRecord, "EVID-2001") is None
