"""PostgreSQL persistence tests (Alembic migrations + remediation store).

These need a real, disposable Postgres because the schema uses JSONB/TSVECTOR.
They are skipped unless COMPLYR_TEST_DATABASE_URL is set, e.g.:

  docker run -d --name complyr-test-pg -e POSTGRES_DB=complyr_test \
    -e POSTGRES_USER=complyr -e POSTGRES_PASSWORD=test -p 55432:5432 postgres:16-alpine
  COMPLYR_TEST_DATABASE_URL=postgresql+psycopg://complyr:test@localhost:55432/complyr_test pytest tests/test_db_store.py

The database is migrated to head at the start and downgraded to base at the end.
"""
import os

import pytest

TEST_DB_URL = os.getenv("COMPLYR_TEST_DATABASE_URL")
if not TEST_DB_URL:
    pytest.skip("COMPLYR_TEST_DATABASE_URL not set", allow_module_level=True)

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, func, inspect, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import auth_middleware  # noqa: E402
from app.auth import create_tenant_key  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import _ALEMBIC_INI, _PROJECT_ROOT  # noqa: E402
import app.main as main_app  # noqa: E402
import app.db  # noqa: E402
import app.pipeline as pipeline  # noqa: E402
from app.models import (Document, DocumentVersion, PipelineRunRecord, RemediationDecisionRecord,  # noqa: E402
                        RemediationPlanRecord, TextChunk)
from team3_remediation import api as remediation_api  # noqa: E402
from team3_remediation import store  # noqa: E402
from team3_remediation.remediation_agent import RemediationAgent  # noqa: E402
from team3_remediation.schemas import ImpactAssessmentInput, ReviewStatus, RiskSeverity  # noqa: E402


def _alembic_config() -> Config:
    cfg = Config(_ALEMBIC_INI)
    cfg.set_main_option("script_location", os.path.join(_PROJECT_ROOT, "alembic"))
    return cfg


@pytest.fixture(scope="module")
def engine():
    # alembic/env.py reads settings.database_url, so point it at the test DB for this module only.
    original_url = settings.database_url
    settings.database_url = TEST_DB_URL
    cfg = _alembic_config()
    command.upgrade(cfg, "head")
    eng = create_engine(TEST_DB_URL)
    yield eng
    eng.dispose()
    command.downgrade(cfg, "base")
    settings.database_url = original_url


@pytest.fixture(autouse=True)
def test_session(engine, monkeypatch):
    # Store and auth middleware functions use module-level SessionLocal; bind them to the test DB.
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(store, "SessionLocal", Session)
    monkeypatch.setattr(auth_middleware, "SessionLocal", Session)
    return Session


def _gap(impact_id: str) -> ImpactAssessmentInput:
    return ImpactAssessmentInput(
        impact_id=impact_id,
        regulation_source="RBI Digital Lending Directions 2025",
        clause_id="Clause 4.2",
        clause_text="All borrower data must be localized in India.",
        citations=["rbi:dld:2025#clause-4.2"],
        nbfc_layer="middle_layer",
        impacted_product="personal_loan_dla",
        impacted_journey="onboarding",
        gap_description="LSP stores borrower data outside India.",
        risk_severity=RiskSeverity.HIGH,
        verification_confidence=0.95,
    )


# ---------- migrations ----------
def test_migration_adds_tenant_id_to_pipeline_runs(engine):
    version_columns = {c["name"]: c for c in inspect(engine).get_columns("alembic_version")}
    assert version_columns["version_num"]["type"].length >= 128
    columns = {c["name"]: c for c in inspect(engine).get_columns("pipeline_runs")}
    assert "tenant_id" in columns
    assert columns["tenant_id"]["nullable"] is False
    indexes = {i["name"] for i in inspect(engine).get_indexes("pipeline_runs")}
    assert "ix_pipeline_runs_tenant_id" in indexes


# ---------- item 1: decisions are never silently dropped ----------
def test_first_decision_on_two_plans_is_persisted_for_both(test_session):
    agent = RemediationAgent()
    plans = [agent.generate_remediation_plan(_gap(f"IMP-DEC-{i}")) for i in (1, 2)]
    for plan in plans:
        store.save_plan(plan, tenant_id="tenant-a")
        agent.human_review_agent.record_decision(plan, "Asha", "GENERAL_COUNSEL", ReviewStatus.APPROVED, "ok")
        store.record_decision_in_db(plan, plan.review_decisions[-1], tenant_id="tenant-a")

    with test_session() as session:
        for plan in plans:
            count = session.scalar(
                select(func.count()).select_from(RemediationDecisionRecord)
                .where(RemediationDecisionRecord.remediation_id == plan.remediation_id)
            )
            assert count == 1, f"decision for {plan.remediation_id} was not persisted"


def _auth_headers(test_session, tenant_id: str, scopes: tuple[str, ...]) -> dict[str, str]:
    with test_session() as session:
        raw_key = create_tenant_key(
            session,
            tenant_id=tenant_id,
            tenant_name=f"Tenant {tenant_id}",
            key_name=f"key-{tenant_id}",
            scopes=scopes,
        )
    return {"Authorization": f"Bearer {raw_key}"}


def _client() -> TestClient:
    return TestClient(remediation_api.app)


# ---------- item 2: tenant-scoped reads ----------
def test_get_plan_returns_only_own_tenant_plans():
    plan = RemediationAgent().generate_remediation_plan(_gap("IMP-TENANT-1"))
    store.save_plan(plan, tenant_id="tenant-a")

    assert store.get_plan(plan.remediation_id, tenant_id="tenant-a") is not None
    assert store.get_plan(plan.remediation_id, tenant_id="tenant-b") is None


def test_api_returns_404_for_another_tenants_plan(test_session):
    plan = RemediationAgent().generate_remediation_plan(_gap("IMP-TENANT-2"))
    store.save_plan(plan, tenant_id="tenant-a")

    client = _client()
    headers_a = _auth_headers(test_session, "tenant-a", ("remediation:read", "remediation:write"))
    headers_b = _auth_headers(test_session, "tenant-b", ("remediation:read", "remediation:write"))
    url = f"/v1/compliance/remediate/{plan.remediation_id}"
    approve = {"reviewer_name": "Ravi", "reviewer_role": "GENERAL_COUNSEL", "decision": "APPROVED", "comments": "ok"}

    assert client.get(url, headers=headers_a).status_code == 200
    assert client.get(url, headers=headers_b).status_code == 404
    assert client.get(f"{url}/dossier", headers=headers_b).status_code == 404
    assert client.post(f"{url}/approve", json=approve, headers=headers_b).status_code == 404


# ---------- item 4: review rules surface as HTTP errors ----------
def test_api_rejects_invalid_decision_and_double_sign(test_session):
    plan = RemediationAgent().generate_remediation_plan(_gap("IMP-RULES-1"))
    store.save_plan(plan, tenant_id="tenant-a")
    client = _client()
    headers = _auth_headers(test_session, "tenant-a", ("remediation:read", "remediation:write"))
    url = f"/v1/compliance/remediate/{plan.remediation_id}/approve"
    body = {"reviewer_name": "Ravi", "reviewer_role": "GENERAL_COUNSEL", "comments": "ok"}

    assert client.post(url, json={**body, "decision": "DISPATCHED"}, headers=headers).status_code == 422
    assert client.post(url, json={**body, "decision": "APPROVED"}, headers=headers).status_code == 200
    assert client.post(url, json={**body, "decision": "APPROVED"}, headers=headers).status_code == 409


# ---------- item 9: /pipeline/trigger validates before queueing ----------
def test_pipeline_trigger_validates_document_and_version(test_session, monkeypatch):
    with test_session() as session:
        doc_a = Document(source_url="https://rbi.org.in/a.pdf", source_page_url="https://rbi.org.in",
                         source_name="test", title="Doc A")
        doc_b = Document(source_url="https://rbi.org.in/b.pdf", source_page_url="https://rbi.org.in",
                         source_name="test", title="Doc B")
        session.add_all([doc_a, doc_b])
        session.flush()
        ver_a = DocumentVersion(document_id=doc_a.id, sha256="a" * 64, object_key="a.pdf")
        ver_b = DocumentVersion(document_id=doc_b.id, sha256="b" * 64, object_key="b.pdf")
        session.add_all([ver_a, ver_b])
        session.commit()

    queued = []
    monkeypatch.setattr(auth_middleware, "SessionLocal", test_session)
    monkeypatch.setattr(main_app, "SessionLocal", test_session)
    monkeypatch.setattr(main_app.celery_app, "send_task",
                        lambda name, args: queued.append(args) or type("Task", (), {"id": "t-1"})())
    headers = _auth_headers(test_session, "tenant-pipe", ("pipeline:read", "pipeline:write"))
    client = TestClient(main_app.app)  # not used as a context manager: lifespan (init_db) does not run

    def trigger(document_id, version_id, use_auth=True):
        return client.post(
            f"/pipeline/trigger?document_id={document_id}&version_id={version_id}",
            headers=headers if use_auth else {},
        ).status_code

    assert trigger(doc_a.id, ver_a.id, use_auth=False) == 401
    assert trigger(999999, ver_a.id) == 404          # unknown document
    assert trigger(doc_a.id, 999999) == 404          # unknown version
    assert trigger(doc_a.id, ver_b.id) == 422        # version of another document
    assert queued == []
    assert trigger(doc_a.id, ver_a.id) == 202
    assert queued == [[doc_a.id, ver_a.id, "tenant-pipe"]]


# ---------- Phase 3 item 11: pipeline never drafts remediation from an assumed profile ----------
def test_pipeline_does_not_create_remediation_without_a_real_profile(test_session, monkeypatch):
    with test_session() as session:
        doc = Document(source_url="https://rbi.org.in/p.pdf", source_page_url="https://rbi.org.in",
                       source_name="test", title="Digital Lending Directions")
        session.add(doc)
        session.flush()
        # Two versions with a real obligation change, so the diff finds items (old code then faked a plan).
        texts = ["The regulated entity may maintain evidence of LSP due diligence.",
                 "The regulated entity shall maintain evidence of LSP due diligence within 30 days."]
        for i, text in enumerate(texts):
            ver = DocumentVersion(document_id=doc.id, sha256=str(i) * 64, object_key=f"p{i}.pdf", normalized_text=text)
            session.add(ver)
            session.flush()
            session.add(TextChunk(version_id=ver.id, page_number=1, char_start=0, char_end=len(text), content=text))
        session.commit()
        plans_before = session.scalar(select(func.count()).select_from(RemediationPlanRecord))

    def no_network(*args, **kwargs):
        raise AssertionError("pipeline must not call the Applicability service")

    monkeypatch.setattr(pipeline, "SessionLocal", test_session)
    monkeypatch.setattr(app.db, "SessionLocal", test_session)  # verifier's Postgres ports import it lazily
    monkeypatch.setattr(pipeline, "_has_real_nvidia_key", lambda: False)
    monkeypatch.setattr("httpx.Client", no_network)

    result = pipeline.run_compliance_pipeline(doc.id, ver.id, tenant_id="tenant-a")

    assert result["status"] == "COMPLETED"
    assert result["verification_id"] is not None
    assert result["diff_job_id"] is not None  # the change was detected...
    with test_session() as session:
        run = session.get(PipelineRunRecord, result["pipeline_run_id"])
        assert run.status == "COMPLETED" and run.tenant_id == "tenant-a" and run.remediation_id is None
        assert session.scalar(select(func.count()).select_from(RemediationPlanRecord)) == plans_before  # ...but no fake plan
    assert "remediation_id" not in result
