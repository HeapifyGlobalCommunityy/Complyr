"""Phase 1 tests: Persistent Regulation/Compliance Repos & Regulator/Board Export Bundles."""
from __future__ import annotations

import io
import json
import sys
import types
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool


def _setup_sqlite_env():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    if "app.db" not in sys.modules:
        try:
            import app.db  # noqa: F401
        except ModuleNotFoundError:
            class _Base(DeclarativeBase):
                pass

            stub = types.ModuleType("app.db")
            stub.Base = _Base
            stub.engine = engine
            stub.SessionLocal = TestingSession
            stub.init_db = lambda: _Base.metadata.create_all(bind=engine)
            sys.modules["app.db"] = stub

    from regulatory import orm_models, pg_repositories
    from app.exports import bundle, router as exports_router

    tables = [
        orm_models.RegRegulationRecord.__table__,
        orm_models.RegClauseRecord.__table__,
        orm_models.RegObligationRecord.__table__,
        orm_models.RegIngestionJobRecord.__table__,
        orm_models.RegAuditEventRecord.__table__,
        orm_models.RegTenantProfileRecord.__table__,
        orm_models.RegAssessmentRecord.__table__,
        orm_models.ExportBundleRecord.__table__,
    ]
    orm_models.Base.metadata.create_all(bind=engine, tables=tables)
    return orm_models, pg_repositories, bundle, exports_router, TestingSession, engine, tables


ORM, REPOS, BUNDLE, EXPORTS_ROUTER, SESSION_FACTORY, ENGINE, TABLES = _setup_sqlite_env()


@pytest.fixture(autouse=True)
def _clean_db():
    with ENGINE.begin() as conn:
        for t in reversed(TABLES):
            conn.execute(t.delete())
    yield


def test_postgres_repos_persist_and_isolate_tenants():
    from regulatory.models import (
        AuditEvent,
        IngestionJob,
        Obligation,
        Regulation,
        RegulationClause,
        RegulationType,
        SourceSpan,
    )

    span = SourceSpan(page=4, char_start=0, char_end=35)
    reg = Regulation(
        id="REG-1",
        title="RBI Digital Lending Directions (owner PAN ABCDE1234F)",
        document_type=next(iter(RegulationType)),
        source="rbi_master_directions",
        source_url="https://rbi.org.in/dld.pdf",
        content_hash="a" * 64,
        version=1,
        publication_date=date(2025, 6, 1),
    )
    clause = RegulationClause(
        id="CL-1",
        regulation_id="REG-1",
        text="Borrower data must stay in India.",
        source_span=span,
    )
    obl = Obligation(
        id="OBL-1",
        regulation_id="REG-1",
        clause_id="CL-1",
        text="Ensure India data localization for LSP storage.",
        source_span=span,
    )

    repo_writer = REPOS.PostgresRegulationRepo(SESSION_FACTORY)
    repo_writer.save_regulation("acme", reg)
    repo_writer.save_clause("acme", clause)
    repo_writer.save_obligation("acme", obl)

    # Fresh repo instance reads durable state
    repo_reader = REPOS.PostgresRegulationRepo(SESSION_FACTORY)
    assert repo_reader.get_regulation("acme", "REG-1").title == reg.title
    assert len(repo_reader.list_regulations("acme")) == 1
    assert len(repo_reader.list_clauses("acme", "REG-1")) == 1
    assert len(repo_reader.list_obligations("acme", "REG-1")) == 1
    assert len(repo_reader.list_all_obligations("acme")) == 1

    # Strict tenant isolation
    assert repo_reader.get_regulation("other", "REG-1") is None
    assert repo_reader.list_clauses("other", "REG-1") is None
    assert repo_reader.list_obligations("other", "REG-1") == []

    # Jobs + idempotency key
    jobs = REPOS.PostgresJobRepo(SESSION_FACTORY)
    job = IngestionJob(job_id="JOB-1", tenant_id="acme", source_url="https://rbi.org.in/dld.pdf", idempotency_key="idem-1")
    jobs.save_job(job)
    assert jobs.get_by_idempotency_key("acme", "idem-1").job_id == "JOB-1"
    assert jobs.get_by_idempotency_key("other", "idem-1") is None
    assert jobs.get_job("other", "JOB-1") is None

    # Profiles & Assessments
    profiles = REPOS.PostgresProfileRepo(SESSION_FACTORY)
    profiles.set_profile("acme", {"layer": "middle_layer", "products": ["personal_loan_dla"]})
    assert profiles.get_profile("acme")["layer"] == "middle_layer"
    assert profiles.get_profile("other") is None

    assessments = REPOS.PostgresAssessmentRepo(SESSION_FACTORY)
    assessments.save("acme", {"check_id": "CHK-1", "status": "AT_RISK", "note": "contact alice@acme.in"})
    assert assessments.get("acme", "CHK-1")["status"] == "AT_RISK"
    assert assessments.get("other", "CHK-1") is None

    # Audit events
    audits = REPOS.PostgresAuditRepo(SESSION_FACTORY)
    audits.append(AuditEvent(event_id="EVT-1", tenant_id="acme", event_type="CHECK_RUN", resource_id="CHK-1"))
    assert len(audits.list_events("acme")) == 1
    assert audits.list_events("other") == []


def test_export_bundle_redacts_pii_verifies_and_detects_tampering(tmp_path: Path):
    from regulatory.models import Regulation, RegulationType

    REPOS.PostgresRegulationRepo(SESSION_FACTORY).save_regulation(
        "acme",
        Regulation(
            id="REG-EXP-1",
            title="RBI KYC update contact rajesh@acme.in PAN ABCDE1234F",
            document_type=next(iter(RegulationType)),
            source="rbi_notifications",
            source_url="https://rbi.org.in/kyc.pdf",
            content_hash="b" * 64,
            version=1,
            publication_date=date(2025, 6, 1),
        ),
    )
    REPOS.PostgresAssessmentRepo(SESSION_FACTORY).save(
        "acme",
        {"check_id": "CHK-EXP-1", "status": "PENDING_REVIEW", "note": "phone 9876543210"},
    )

    storage = BUNDLE.LocalExportStorage(root_dir=str(tmp_path))
    app = FastAPI()
    app.state.export_storage = storage
    app.state.export_session_factory = SESSION_FACTORY

    @app.middleware("http")
    async def inject_auth(request: Request, call_next):
        tid = request.headers.get("X-Test-Tenant")
        if tid:
            request.state.tenant_id = tid
            request.state.api_key_id = "key_test"
        return await call_next(request)

    app.include_router(EXPORTS_ROUTER.router)
    client = TestClient(app)

    # Unauthenticated -> 401
    assert client.post("/v1/exports", json={"title": "Q4 Pack"}).status_code == 401

    headers = {"X-Test-Tenant": "acme"}
    created = client.post(
        "/v1/exports",
        headers=headers,
        json={"title": "Q4 Regulator Pack", "export_type": "regulator_pack", "redact_pii": True},
    )
    assert created.status_code == 201
    exp_id = created.json()["export_id"]
    assert created.json()["pii_redacted"] is True

    # Cross-tenant cannot access/verify/download
    other_headers = {"X-Test-Tenant": "other"}
    assert client.get(f"/v1/exports/{exp_id}", headers=other_headers).status_code == 404
    assert client.get(f"/v1/exports/{exp_id}/verify", headers=other_headers).status_code == 404
    assert client.get(f"/v1/exports/{exp_id}/download", headers=other_headers).status_code == 404

    # Verify succeeds
    ver = client.get(f"/v1/exports/{exp_id}/verify", headers=headers)
    assert ver.status_code == 200
    assert ver.json()["valid"] is True

    # Download contains manifest.json and REDACTED JSON (no raw PII)
    dl = client.get(f"/v1/exports/{exp_id}/download", headers=headers)
    assert dl.status_code == 200
    with zipfile.ZipFile(io.BytesIO(dl.content), "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "data/regulations.json" in names
        regs_raw = zf.read("data/regulations.json").decode("utf-8")
        assert "ABCDE1234F" not in regs_raw
        assert "rajesh@acme.in" not in regs_raw
        checks_raw = zf.read("data/assessments.json").decode("utf-8")
        assert "9876543210" not in checks_raw

    # Tamper with ZIP on disk -> verify fails and download returns 409 Conflict
    zip_path = tmp_path / "acme" / f"{exp_id}.zip"
    zip_path.write_bytes(zip_path.read_bytes() + b"tampered")
    bad_ver = client.get(f"/v1/exports/{exp_id}/verify", headers=headers)
    assert bad_ver.json()["valid"] is False
    assert client.get(f"/v1/exports/{exp_id}/download", headers=headers).status_code == 409


def test_export_storage_blocks_path_traversal(tmp_path: Path):
    storage = BUNDLE.LocalExportStorage(root_dir=str(tmp_path))
    with pytest.raises(ValueError, match="Invalid export storage path"):
        storage.put("../../escape.zip", b"evil")
