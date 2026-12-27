"""Tests for Phase 2 Persistent Audit Evidence Vault and AuditAgent compatibility."""
from __future__ import annotations

import importlib.util
import os
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import psycopg  # noqa: F401
except ImportError:
    os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

# When running outside Docker without the `alembic` package installed, the repo's
# `./alembic/` folder resolves as an empty namespace package and breaks `app.db` import.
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
from sqlalchemy import create_engine, delete, update
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.audit_vault import AuditVaultService, GENESIS_HASH, _acquire_pg_advisory_lock
from app.models import AuditEvidenceEntry, AuditEvidencePack


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "JSON"


@compiles(TSVECTOR, "sqlite")
def _compile_tsvector_sqlite(type_, compiler, **kw):
    return "TEXT"


def _load_audit_agent_cls():
    try:
        from orchestration.audit_agent import AuditAgent

        return AuditAgent
    except ModuleNotFoundError:
        root = Path(__file__).resolve().parents[1]
        if "orchestration" not in sys.modules:
            pkg = types.ModuleType("orchestration")
            pkg.__path__ = [str(root / "orchestration")]
            sys.modules["orchestration"] = pkg
        contracts_spec = importlib.util.spec_from_file_location(
            "orchestration.contracts", root / "orchestration" / "contracts.py"
        )
        contracts_mod = importlib.util.module_from_spec(contracts_spec)
        sys.modules["orchestration.contracts"] = contracts_mod
        contracts_spec.loader.exec_module(contracts_mod)

        audit_spec = importlib.util.spec_from_file_location(
            "orchestration.audit_agent", root / "orchestration" / "audit_agent.py"
        )
        audit_mod = importlib.util.module_from_spec(audit_spec)
        sys.modules["orchestration.audit_agent"] = audit_mod
        audit_spec.loader.exec_module(audit_mod)
        return audit_mod.AuditAgent


AuditAgent = _load_audit_agent_cls()


@pytest.fixture
def vault_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AuditEvidenceEntry.__table__.create(engine)
    AuditEvidencePack.__table__.create(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    vault = AuditVaultService(session_factory=session_factory)
    return vault, session_factory


def test_record_first_event_uses_genesis_hash_and_sequence_one(vault_db):
    vault, _ = vault_db
    entry = vault.record_event(
        tenant_id="tenant-a",
        workflow_id="wf-1",
        event_type="ingestion.completed",
        subject_type="document_version",
        subject_id="doc:1:v2",
        actor_id="system",
        actor_role="PIPELINE",
        payload={"document_id": 1, "version_id": 2},
        artifact_ref="s3://complyr/doc-1-v2.pdf",
        artifact_sha256="a" * 64,
    )

    assert entry["entry_id"].startswith("AEV-")
    assert entry["sequence_no"] == 1
    assert entry["prev_entry_hash"] == GENESIS_HASH
    assert len(entry["payload_sha256"]) == 64
    assert len(entry["entry_hash"]) == 64
    assert entry["artifact_ref"] == "s3://complyr/doc-1-v2.pdf"
    assert datetime.fromisoformat(entry["recorded_at"]).tzinfo == timezone.utc


def test_record_multiple_chained_events_and_sequence_order(vault_db):
    vault, _ = vault_db
    e1 = vault.record_event(
        tenant_id="tenant-a",
        workflow_id="wf-chain",
        event_type="step.1",
        payload={"step": 1},
    )
    e2 = vault.record_event(
        tenant_id="tenant-a",
        workflow_id="wf-chain",
        event_type="step.2",
        payload={"step": 2},
    )
    e3 = vault.record_event(
        tenant_id="tenant-a",
        workflow_id="wf-chain",
        event_type="step.3",
        payload={"step": 3},
    )

    assert [e1["sequence_no"], e2["sequence_no"], e3["sequence_no"]] == [1, 2, 3]
    assert e1["prev_entry_hash"] == GENESIS_HASH
    assert e2["prev_entry_hash"] == e1["entry_hash"]
    assert e3["prev_entry_hash"] == e2["entry_hash"]

    events = vault.get_events(tenant_id="tenant-a", workflow_id="wf-chain")
    assert [e["sequence_no"] for e in events] == [1, 2, 3]
    assert [e["entry_id"] for e in events] == [e1["entry_id"], e2["entry_id"], e3["entry_id"]]


def test_concurrent_record_events_produce_unique_monotonic_sequences(vault_db):
    vault, _ = vault_db

    def _worker(idx: int):
        return vault.record_event(
            tenant_id="tenant-conc",
            workflow_id="wf-conc",
            event_type="concurrent.event",
            payload={"worker": idx},
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_worker, range(10)))

    assert sorted(r["sequence_no"] for r in results) == list(range(1, 11))
    verification = vault.verify_chain(tenant_id="tenant-conc", workflow_id="wf-conc")
    assert verification["valid"] is True
    assert verification["checked_entries"] == 10


def test_verify_chain_succeeds_and_detects_tampering(vault_db):
    vault, session_factory = vault_db
    e1 = vault.record_event(tenant_id="tenant-a", workflow_id="wf-1", event_type="a", payload={"v": 1})
    e2 = vault.record_event(tenant_id="tenant-a", workflow_id="wf-1", event_type="b", payload={"v": 2})
    e3 = vault.record_event(tenant_id="tenant-a", workflow_id="wf-1", event_type="c", payload={"v": 3})

    ok = vault.verify_chain(tenant_id="tenant-a", workflow_id="wf-1")
    assert ok["valid"] is True
    assert ok["checked_entries"] == 3
    assert ok["head_hashes"]["wf-1"] == e3["entry_hash"]

    # 1. Tamper with payload_json
    with session_factory() as session:
        session.execute(
            update(AuditEvidenceEntry)
            .where(AuditEvidenceEntry.entry_id == e2["entry_id"])
            .values(payload_json={"v": 999})
        )
        session.commit()
    res_payload = vault.verify_chain(tenant_id="tenant-a", workflow_id="wf-1")
    assert res_payload["valid"] is False
    assert any(err["issue"] == "PAYLOAD_HASH_MISMATCH" for err in res_payload["errors"])

    # Restore e2 payload, tamper with timestamp
    with session_factory() as session:
        session.execute(
            update(AuditEvidenceEntry)
            .where(AuditEvidenceEntry.entry_id == e2["entry_id"])
            .values(
                payload_json={"v": 2},
                recorded_at=datetime.fromisoformat(e2["recorded_at"]) + timedelta(seconds=10),
            )
        )
        session.commit()
    res_ts = vault.verify_chain(tenant_id="tenant-a", workflow_id="wf-1")
    assert res_ts["valid"] is False
    assert any(err["issue"] == "ENTRY_HASH_MISMATCH" for err in res_ts["errors"])

    # Restore e2 timestamp, delete e2 to simulate row deletion / sequence gap
    with session_factory() as session:
        session.execute(
            delete(AuditEvidenceEntry).where(AuditEvidenceEntry.entry_id == e2["entry_id"])
        )
        session.commit()
    res_del = vault.verify_chain(tenant_id="tenant-a", workflow_id="wf-1")
    assert res_del["valid"] is False
    issues = {err["issue"] for err in res_del["errors"]}
    assert "SEQUENCE_GAP_OR_MISMATCH" in issues
    assert "PREV_HASH_MISMATCH" in issues
    assert e1["entry_id"]  # silence unused check


def test_append_only_service_exposes_no_update_or_delete(vault_db):
    vault, _ = vault_db
    public_methods = [m for m in dir(vault) if not m.startswith("_")]
    assert not any(m.startswith(("update", "delete", "remove")) for m in public_methods)


def test_tenant_isolation_on_events_chain_and_packs(vault_db):
    vault, _ = vault_db
    vault.record_event(tenant_id="tenant-a", workflow_id="wf-shared", event_type="ev.a", payload={"a": 1})
    vault.record_event(tenant_id="tenant-b", workflow_id="wf-shared", event_type="ev.b", payload={"b": 2})

    events_a = vault.get_events(tenant_id="tenant-a", workflow_id="wf-shared")
    events_b = vault.get_events(tenant_id="tenant-b", workflow_id="wf-shared")
    assert len(events_a) == 1 and events_a[0]["event_type"] == "ev.a"
    assert len(events_b) == 1 and events_b[0]["event_type"] == "ev.b"

    pack_a = vault.create_evidence_pack(tenant_id="tenant-a", workflow_id="wf-shared")
    assert vault.get_evidence_pack(pack_a["pack_id"], tenant_id="tenant-a") is not None
    assert vault.get_evidence_pack(pack_a["pack_id"], tenant_id="tenant-b") is None

    cross_verify = vault.verify_pack(pack_a["pack_id"], tenant_id="tenant-b")
    assert cross_verify["valid"] is False
    assert cross_verify["errors"][0]["issue"] == "PACK_NOT_FOUND"


def test_evidence_pack_persistence_retrieval_and_tamper_detection(vault_db):
    vault, session_factory = vault_db
    vault.record_event(
        tenant_id="tenant-a",
        workflow_id="wf-pack",
        event_type="remediation.approved",
        payload={"plan_id": "REM-1234"},
        artifact_ref="remediation://REM-1234",
        artifact_sha256="b" * 64,
    )

    pack = vault.create_evidence_pack(
        tenant_id="tenant-a",
        workflow_id="wf-pack",
        export_metadata={"requested_by": "auditor-1"},
    )
    assert pack["pack_id"].startswith("PACK-")
    assert len(pack["manifest_hash"]) == 64
    assert pack["export_metadata"]["chain_verified_at_creation"] is True

    fetched = vault.get_evidence_pack(pack["pack_id"], tenant_id="tenant-a")
    assert fetched is not None
    assert fetched["manifest_hash"] == pack["manifest_hash"]

    verified = vault.verify_pack(pack["pack_id"], tenant_id="tenant-a")
    assert verified["valid"] is True
    assert verified["chain_valid"] is True

    # Tamper with stored manifest_json
    with session_factory() as session:
        session.execute(
            update(AuditEvidencePack)
            .where(AuditEvidencePack.pack_id == pack["pack_id"])
            .values(manifest_json={"tampered": True})
        )
        session.commit()

    tampered = vault.verify_pack(pack["pack_id"], tenant_id="tenant-a")
    assert tampered["valid"] is False
    assert any(err["issue"] == "PACK_INTEGRITY_HASH_MISMATCH" for err in tampered["errors"])


def test_audit_agent_backward_compatibility_and_vault_enrichment(vault_db):
    vault, _ = vault_db
    state = {
        "schema_version": "1.0",
        "workflow_id": "assess-123",
        "tenant_id": "tenant-a",
        "status": "PLAN_APPROVED",
        "verified_change_event": {"artifact_ref": "artifact://reg/v2"},
        "remediation": {
            "remediation_id": "REM-ABCD1234",
            "policy_redlines": [{"document_target": "LSP MSA"}],
            "tickets": [{"ticket_id": "TIK-1"}],
        },
        "approval": {"decision": "APPROVED", "reviewer_id": "cro-1", "reviewer_role": "CRO"},
        "audit": [{"event": "remediation.drafted"}],
    }

    # 1. DB-free mode (backward compatible, honest about unstored sections)
    db_free_agent = AuditAgent()
    assert db_free_agent.version == "orchestration.audit/1.0"
    manifest_local = db_free_agent.build_evidence_manifest(state)
    assert manifest_local["evidence_pack_ref"].startswith("audit://tenant-a/assess-123/")
    assert len(manifest_local["manifest_hash"]) == 64
    assert manifest_local["event_count"] == 1
    assert manifest_local["agent_version"] == "orchestration.audit/1.0"
    assert manifest_local["persisted"] is False
    assert manifest_local["artifact_refs"] == ["artifact://reg/v2"]
    assert manifest_local["unstored_remediation_sections"] == ["policy_redlines", "tickets"]

    # 2. Vault-backed mode enriches persisted refs & stores pack + audit event
    vault.record_event(
        tenant_id="tenant-a",
        workflow_id="assess-123",
        event_type="verification.completed",
        payload={"verdict": "verified"},
        artifact_ref="vault://verifications/VER-1",
        artifact_sha256="c" * 64,
    )
    vault_agent = AuditAgent(vault=vault)
    manifest_persisted = vault_agent.build_evidence_manifest(state)
    assert manifest_persisted["persisted"] is True
    assert manifest_persisted["pack_id"].startswith("PACK-")
    assert manifest_persisted["evidence_pack_ref"].startswith("vault://packs/tenant-a/PACK-")
    assert manifest_persisted["artifact_refs"] == ["artifact://reg/v2", "vault://verifications/VER-1"]

    pack_check = vault.verify_pack(manifest_persisted["pack_id"], tenant_id="tenant-a")
    assert pack_check["valid"] is True
    assert pack_check["chain_valid"] is True


def test_alembic_migration_0005_metadata():
    root = Path(__file__).resolve().parents[1]
    mig_path = root / "alembic" / "versions" / "0005_audit_vault_and_remediation_closure.py"
    spec = importlib.util.spec_from_file_location("mig_0005", mig_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0005_audit_vault_and_remediation_closure"
    assert mod.down_revision == "0004_tenant_profile_map"


def test_tail_deletion_and_full_truncation_detected(vault_db):
    vault, session_factory = vault_db
    e1 = vault.record_event(tenant_id="tenant-a", workflow_id="wf-tail", event_type="s1", payload={"n": 1})
    e2 = vault.record_event(tenant_id="tenant-a", workflow_id="wf-tail", event_type="s2", payload={"n": 2})
    e3 = vault.record_event(tenant_id="tenant-a", workflow_id="wf-tail", event_type="s3", payload={"n": 3})

    # Even without a pack, explicit anchor detects last-event deletion
    with session_factory() as session:
        session.execute(delete(AuditEvidenceEntry).where(AuditEvidenceEntry.entry_id == e3["entry_id"]))
        session.commit()

    unanchored_ok = vault.verify_chain(tenant_id="tenant-a", workflow_id="wf-tail")
    assert unanchored_ok["checked_entries"] == 2
    anchored_fail = vault.verify_chain(
        tenant_id="tenant-a",
        workflow_id="wf-tail",
        expected_head_hash=e3["entry_hash"],
        expected_min_events=3,
    )
    assert anchored_fail["valid"] is False
    issues = {err["issue"] for err in anchored_fail["errors"]}
    assert "CHAIN_TRUNCATED" in issues
    assert "EXPECTED_HEAD_NOT_FOUND" in issues

    # Seal pack at 2 remaining events (e1, e2)
    pack = vault.create_evidence_pack(tenant_id="tenant-a", workflow_id="wf-tail")
    assert pack["event_count"] == 2
    assert pack["export_metadata"]["chain_head_hash"] == e2["entry_hash"]
    assert pack["export_metadata"]["chain_event_count"] == 2

    # Appending newer event e4 keeps pack valid (e2 is still a valid ancestor at seq 2)
    e4 = vault.record_event(tenant_id="tenant-a", workflow_id="wf-tail", event_type="s4", payload={"n": 4})
    assert e4["sequence_no"] == 3
    assert vault.verify_pack(pack["pack_id"], tenant_id="tenant-a")["valid"] is True

    # Delete e2/e4 (leaving only e1 -> truncated before anchored head e2)
    with session_factory() as session:
        session.execute(
            delete(AuditEvidenceEntry).where(AuditEvidenceEntry.entry_id.in_([e2["entry_id"], e4["entry_id"]]))
        )
        session.commit()

    chain_after_tail_del = vault.verify_chain(tenant_id="tenant-a", workflow_id="wf-tail")
    assert chain_after_tail_del["valid"] is False
    assert any(err["issue"] == "ANCHORED_HEAD_MISSING" for err in chain_after_tail_del["errors"])

    pack_after_tail_del = vault.verify_pack(pack["pack_id"], tenant_id="tenant-a")
    assert pack_after_tail_del["valid"] is False
    assert any(err["issue"] in {"CHAIN_TRUNCATED", "ANCHORED_HEAD_MISSING"} for err in pack_after_tail_del["errors"])

    # Full truncation (delete remaining e1) must also fail both verify_chain and verify_pack
    with session_factory() as session:
        session.execute(delete(AuditEvidenceEntry).where(AuditEvidenceEntry.entry_id == e1["entry_id"]))
        session.commit()

    chain_empty = vault.verify_chain(tenant_id="tenant-a", workflow_id="wf-tail")
    assert chain_empty["valid"] is False
    assert any(err["issue"] == "CHAIN_TRUNCATED" for err in chain_empty["errors"])

    pack_empty = vault.verify_pack(pack["pack_id"], tenant_id="tenant-a")
    assert pack_empty["valid"] is False
    assert any(err["issue"] == "CHAIN_TRUNCATED" for err in pack_empty["errors"])


def test_export_metadata_and_manifest_hash_tampering_detected(vault_db):
    vault, session_factory = vault_db
    vault.record_event(tenant_id="tenant-a", workflow_id="wf-meta", event_type="ev", payload={"k": "v"})
    pack = vault.create_evidence_pack(
        tenant_id="tenant-a",
        workflow_id="wf-meta",
        export_metadata={"requested_by": "auditor-1"},
    )

    # 1. Tamper with export_metadata (without changing pack_integrity_sha256)
    tampered_meta = dict(pack["export_metadata"])
    tampered_meta["requested_by"] = "attacker"
    with session_factory() as session:
        session.execute(
            update(AuditEvidencePack)
            .where(AuditEvidencePack.pack_id == pack["pack_id"])
            .values(export_metadata=tampered_meta)
        )
        session.commit()

    res_meta = vault.verify_pack(pack["pack_id"], tenant_id="tenant-a")
    assert res_meta["valid"] is False
    assert any(err["issue"] == "PACK_INTEGRITY_HASH_MISMATCH" for err in res_meta["errors"])

    # Restore export_metadata, tamper with manifest_hash
    with session_factory() as session:
        session.execute(
            update(AuditEvidencePack)
            .where(AuditEvidencePack.pack_id == pack["pack_id"])
            .values(export_metadata=pack["export_metadata"], manifest_hash="f" * 64)
        )
        session.commit()

    res_hash = vault.verify_pack(pack["pack_id"], tenant_id="tenant-a")
    assert res_hash["valid"] is False
    issues = {err["issue"] for err in res_hash["errors"]}
    assert "MANIFEST_HASH_MISMATCH" in issues
    assert "PACK_INTEGRITY_HASH_MISMATCH" in issues


def test_create_evidence_pack_rejects_corrupted_chain_and_unverifiable_or_mismatched_manifests(vault_db):
    vault, session_factory = vault_db
    e1 = vault.record_event(tenant_id="tenant-a", workflow_id="wf-check", event_type="ev", payload={"ok": True})

    # External manifest mismatches
    with pytest.raises(ValueError, match="manifest tenant_id"):
        vault.create_evidence_pack(
            tenant_id="tenant-a",
            workflow_id="wf-check",
            manifest={"tenant_id": "tenant-b", "workflow_id": "wf-check"},
        )
    with pytest.raises(ValueError, match="manifest workflow_id"):
        vault.create_evidence_pack(
            tenant_id="tenant-a",
            workflow_id="wf-check",
            manifest={"tenant_id": "tenant-a", "workflow_id": "wf-other"},
        )
    with pytest.raises(ValueError, match="canonical_payload tenant_id"):
        vault.create_evidence_pack(
            tenant_id="tenant-a",
            workflow_id="wf-check",
            manifest={"artifact_refs": []},
            canonical_payload={"tenant_id": "tenant-b", "workflow_id": "wf-check"},
        )
    with pytest.raises(ValueError, match="canonical_payload workflow_id"):
        vault.create_evidence_pack(
            tenant_id="tenant-a",
            workflow_id="wf-check",
            manifest={"artifact_refs": []},
            canonical_payload={"tenant_id": "tenant-a", "workflow_id": "wf-other"},
        )
    with pytest.raises(ValueError, match="cannot be verified without canonical_payload"):
        vault.create_evidence_pack(
            tenant_id="tenant-a",
            workflow_id="wf-check",
            manifest={"manifest_hash": "a" * 64, "artifact_refs": []},
        )
    with pytest.raises(ValueError, match="does not match canonical_payload"):
        vault.create_evidence_pack(
            tenant_id="tenant-a",
            workflow_id="wf-check",
            manifest={"manifest_hash": "0" * 64, "artifact_refs": []},
            canonical_payload={"tenant_id": "tenant-a", "workflow_id": "wf-check"},
        )

    # Corrupt chain -> create_evidence_pack must refuse to create a pack
    with session_factory() as session:
        session.execute(
            update(AuditEvidenceEntry)
            .where(AuditEvidenceEntry.entry_id == e1["entry_id"])
            .values(payload_json={"ok": False})
        )
        session.commit()

    with pytest.raises(ValueError, match="corrupted audit chain"):
        vault.create_evidence_pack(tenant_id="tenant-a", workflow_id="wf-check")


def test_pg_advisory_lock_sql_cast_and_sequence_retry():
    executed = []

    class _FakeDialect:
        name = "postgresql"

    class _FakeBind:
        dialect = _FakeDialect()

    class _FakePgSession:
        def get_bind(self):
            return _FakeBind()

        def execute(self, stmt, params):
            executed.append((str(stmt), params))

    _acquire_pg_advisory_lock(_FakePgSession(), "tenant-x", "wf-y")
    assert len(executed) == 2
    rls_sql, rls_params = executed[0]
    assert "set_config('app.tenant_id'" in rls_sql
    assert rls_params == {"tid": "tenant-x"}
    sql_text, params = executed[1]
    assert "hashtext(CAST(:tid AS text))" in sql_text
    assert "hashtext(CAST(:wid AS text))" in sql_text
    assert params == {"tid": "tenant-x", "wid": "wf-y"}

    # Verify bounded retry when a sequence uniqueness conflict occurs once
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AuditEvidenceEntry.__table__.create(engine)
    AuditEvidencePack.__table__.create(engine)
    base_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    attempts = {"count": 0}

    class _FlakySession:
        def __init__(self):
            self._inner = base_factory()

        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, *args):
            return self._inner.__exit__(*args)

        def get_bind(self):
            return self._inner.get_bind()

        def scalar(self, *args, **kwargs):
            return self._inner.scalar(*args, **kwargs)

        def add(self, obj):
            return self._inner.add(obj)

        def rollback(self):
            return self._inner.rollback()

        def commit(self):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise IntegrityError(
                    "INSERT", {}, Exception("UNIQUE constraint failed: uq_audit_evidence_tenant_wf_seq")
                )
            return self._inner.commit()

    flaky_vault = AuditVaultService(session_factory=_FlakySession)
    entry = flaky_vault.record_event(tenant_id="t1", workflow_id="w1", event_type="ev", payload={"x": 1})
    assert attempts["count"] == 2
    assert entry["sequence_no"] == 1


@pytest.mark.parametrize("bad_wf", ["", "   ", "\t\n"])
def test_get_events_and_verify_chain_reject_empty_or_whitespace_workflow_id(vault_db, bad_wf):
    vault, _ = vault_db
    vault.record_event(tenant_id="tenant-a", workflow_id="wf-valid", event_type="ev", payload={"a": 1})

    with pytest.raises(ValueError, match="workflow_id"):
        vault.get_events(tenant_id="tenant-a", workflow_id=bad_wf)

    with pytest.raises(ValueError, match="workflow_id"):
        vault.verify_chain(tenant_id="tenant-a", workflow_id=bad_wf)

    # workflow_id=None remains supported
    assert len(vault.get_events(tenant_id="tenant-a", workflow_id=None)) == 1
    assert vault.verify_chain(tenant_id="tenant-a", workflow_id=None)["valid"] is True


def test_audit_agent_build_evidence_manifest_idempotent_and_updates_on_change(vault_db):
    vault, session_factory = vault_db
    vault_agent = AuditAgent(vault=vault)

    state = {
        "schema_version": "1.0",
        "workflow_id": "assess-idem",
        "tenant_id": "tenant-a",
        "status": "PLAN_APPROVED",
        "verified_change_event": {"artifact_ref": "artifact://reg/v2"},
        "approval": {"decision": "APPROVED", "reviewer_id": "cro-1", "reviewer_role": "CRO"},
        "audit": [{"event": "remediation.drafted"}],
    }

    m1 = vault_agent.build_evidence_manifest(state)
    m2 = vault_agent.build_evidence_manifest(state)

    assert m1["persisted"] is True
    assert m2["persisted"] is True
    assert m2["pack_id"] == m1["pack_id"]
    assert m2["evidence_pack_ref"] == m1["evidence_pack_ref"]
    assert m2["manifest_hash"] == m1["manifest_hash"]

    events_after_repeat = vault.get_events(tenant_id="tenant-a", workflow_id="assess-idem")
    assert len(events_after_repeat) == 1
    with session_factory() as session:
        pack_count = session.query(AuditEvidencePack).filter_by(
            tenant_id="tenant-a", workflow_id="assess-idem"
        ).count()
        assert pack_count == 1

    # 1. Changed state produces a new manifest & pack
    updated_state = {
        **state,
        "status": "CLOSED",
        "audit": [*state["audit"], {"event": "closure.verified"}],
    }
    m3 = vault_agent.build_evidence_manifest(updated_state)
    assert m3["pack_id"] != m1["pack_id"]
    assert m3["manifest_hash"] != m1["manifest_hash"]

    # 2. New vault evidence (even without state change) produces a new pack anchoring it
    vault.record_event(
        tenant_id="tenant-a",
        workflow_id="assess-idem",
        event_type="evidence.verified",
        payload={"verdict": "verified"},
    )
    m4 = vault_agent.build_evidence_manifest(updated_state)
    assert m4["pack_id"] != m3["pack_id"]
    assert vault.verify_pack(m4["pack_id"], tenant_id="tenant-a")["valid"] is True
    assert vault.verify_pack(m1["pack_id"], tenant_id="tenant-a")["valid"] is True
