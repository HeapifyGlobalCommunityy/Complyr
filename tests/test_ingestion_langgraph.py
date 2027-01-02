"""Real local PDF extraction + transactional handoff; external models are disabled.

Broker notification failures are explicit test doubles, not substituted agents.
SQLite covers atomic ingestion enqueue; the opt-in PostgreSQL test below exercises
the production store/checkpointer and worker recovery against a disposable database.
"""
import json
import uuid

import fitz
import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app import crawler
from app.celery_app import celery_app
from app.config import settings
from app.models import Document, DocumentVersion, TextChunk
from orchestration.contracts import new_regulatory_run
from orchestration.ingestion import enqueue_persisted_regulatory


@compiles(JSONB, "sqlite")
def compile_json(_type, _compiler, **kw):
    return "JSON"


@compiles(TSVECTOR, "sqlite")
def compile_vector(_type, _compiler, **kw):
    return "TEXT"


def pdf(content):
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 60), content)
        return doc.tobytes()


@pytest.fixture
def ingestion_db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "ingestion.sqlite3"))

    @event.listens_for(engine, "connect")
    def fts_test_adapter(connection, _record):
        connection.create_function("to_tsvector", 2, lambda _language, content: content)

    for table in (Document.__table__, DocumentVersion.__table__, TextChunk.__table__):
        table.create(engine)
    with engine.begin() as conn:
        # Same durable-request columns/uniqueness as migration 0010; only a local
        # transaction test, not an emulation of the PostgreSQL checkpointer.
        conn.execute(text("CREATE TABLE orchestration_runs (workflow_id TEXT PRIMARY KEY, "
            "graph TEXT NOT NULL, tenant_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, "
            "status TEXT NOT NULL, initial_json TEXT, result_json TEXT, checkpoint_thread_id TEXT, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "UNIQUE(graph,tenant_id,idempotency_key))"))
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(settings, "document_storage_dir", str(tmp_path / "artifacts"))
    monkeypatch.setattr(settings, "auto_pipeline_enabled", True)
    notifications = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, args: notifications.append((name, args)))
    yield factory, notifications
    engine.dispose()


def candidate():
    return crawler.Candidate("https://rbi.org.in/synthetic-test-only.pdf", "Synthetic local test",
                             "synthetic-test-only", "https://rbi.org.in/")


def rows(factory):
    with factory() as session:
        return session.execute(text("SELECT * FROM orchestration_runs ORDER BY created_at")).mappings().all()


def test_crawler_commits_real_extraction_and_graph_request_together(ingestion_db):
    factory, notifications = ingestion_db
    source = pdf("Synthetic test: The entity may retain evidence.")
    assert crawler.process_pdf_content(candidate(), source) == "ingested"
    saved = rows(factory)
    assert len(saved) == 1
    initial = json.loads(saved[0]["initial_json"])
    assert saved[0]["graph"] == "regulatory" and saved[0]["tenant_id"] == ""
    assert initial["document"]["ingestion_mode"] == "persisted"
    assert initial["previous_document"] is None
    assert initial["dispatch_targets"] == []  # No invented NBFC profiles.
    with factory() as session:
        version = session.get(DocumentVersion, initial["document"]["version_id"])
        assert version.normalized_text.strip()
        assert version.sha256 == initial["document"]["content_hash"]
        assert session.scalar(select(func.count()).select_from(TextChunk)) > 0
    assert notifications == [("app.tasks.run_regulatory_workflow_task", [saved[0]["workflow_id"]])]
    assert crawler.process_pdf_content(candidate(), source) == "unchanged"
    assert len(rows(factory)) == 1 and len(notifications) == 1


def test_previous_version_and_api_identity_match_transactional_enqueue(ingestion_db):
    factory, _ = ingestion_db
    for body in ("Synthetic test: The entity may retain evidence.",
                 "Synthetic test: The entity shall retain evidence within 30 days."):
        crawler.process_pdf_content(candidate(), pdf(body))
    saved = rows(factory)
    assert len(saved) == 2
    first, second = [json.loads(row["initial_json"]) for row in saved]
    assert second["previous_document"]["version_id"] == first["document"]["version_id"]
    assert second["previous_document"]["content_hash"] == first["document"]["content_hash"]
    api_initial = new_regulatory_run(second["document"], second["previous_document"])
    assert api_initial["idempotency_key"] == second["idempotency_key"]
    with factory() as session:
        version = session.get(DocumentVersion, second["document"]["version_id"])
        assert enqueue_persisted_regulatory(session, version) == saved[1]["workflow_id"]
        session.commit()
    assert len(rows(factory)) == 2


def test_legacy_contract_cannot_collide_with_persisted_work(ingestion_db):
    factory, _ = ingestion_db
    crawler.process_pdf_content(candidate(), pdf("Synthetic test source for idempotency boundary checks."))
    initial = json.loads(rows(factory)[0]["initial_json"])
    supplied = dict(initial["document"])
    supplied.pop("ingestion_mode")
    assert new_regulatory_run(supplied)["idempotency_key"] != initial["idempotency_key"]


def test_verifier_corpus_uses_current_database_factory(ingestion_db, monkeypatch):
    import asyncio
    import app.db
    from orchestration.production_agents import SqlAlchemyCorpusRepo

    factory, _ = ingestion_db
    crawler.process_pdf_content(candidate(), pdf("Synthetic source for verifier database binding."))
    initial = json.loads(rows(factory)[0]["initial_json"])
    monkeypatch.setattr(app.db, "SessionLocal", factory)
    repository = SqlAlchemyCorpusRepo()
    assert repository.session_factory is factory
    document = asyncio.run(repository.get_document(str(initial["document"]["version_id"])))
    assert document is not None and document.status == "active"


def test_broker_outage_does_not_lose_saved_graph_request(ingestion_db, monkeypatch):
    factory, _ = ingestion_db

    def unavailable(*args, **kwargs):
        raise ConnectionError("Synthetic broker outage")

    monkeypatch.setattr(celery_app, "send_task", unavailable)
    assert crawler.process_pdf_content(candidate(), pdf("Synthetic source for recovery.")) == "ingested"
    assert rows(factory)[0]["status"] == "RUNNING"
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(DocumentVersion)) == 1


def test_enqueue_failure_rolls_back_ingestion_and_chunks(ingestion_db):
    factory, notifications = ingestion_db
    with factory() as session:
        session.execute(text("DROP TABLE orchestration_runs"))
        session.commit()
    with pytest.raises(Exception, match="orchestration_runs"):
        crawler.process_pdf_content(candidate(), pdf("Synthetic rollback test source."))
    with factory() as session:
        for model in (Document, DocumentVersion, TextChunk):
            assert session.scalar(select(func.count()).select_from(model)) == 0
    assert notifications == []


def test_disabled_automatic_processing_preserves_manual_ingestion(ingestion_db, monkeypatch):
    factory, notifications = ingestion_db
    monkeypatch.setattr(settings, "auto_pipeline_enabled", False)
    assert crawler.process_pdf_content(candidate(), pdf("Synthetic manual-only source without automatic execution.")) == "ingested"
    assert rows(factory) == [] and notifications == []


def test_automatic_ingestion_refuses_an_unrecoverable_sqlite_backend(ingestion_db, monkeypatch):
    factory, notifications = ingestion_db
    monkeypatch.setenv("ORCHESTRATION_BACKEND", "sqlite")
    with pytest.raises(ValueError, match="requires PostgreSQL orchestration"):
        crawler.process_pdf_content(candidate(), pdf("Synthetic source for backend mismatch check."))
    assert rows(factory) == [] and notifications == []
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(DocumentVersion)) == 0


@pytest.mark.parametrize("graph,expected_error", [("regulatory", False), ("assessment", True)])
def test_worker_wakes_only_global_regulatory_requests_and_closes(monkeypatch, graph, expected_error):
    from app.tasks import run_regulatory_workflow_task
    import orchestration.service as module

    calls = []

    class WorkerServiceDouble:
        def status(self, workflow_id, tenant_id):
            assert tenant_id == ""
            return {"workflow_id": workflow_id, "graph": graph, "status": "PAUSED"}

        def execute_background(self, workflow_id, tenant_id):
            calls.append((workflow_id, tenant_id))

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(module, "OrchestrationService", WorkerServiceDouble)
    if expected_error:
        with pytest.raises(ValueError, match="Global regulatory"):
            run_regulatory_workflow_task.run("synthetic-workflow")
        assert calls == ["closed"]
    else:
        assert run_regulatory_workflow_task.run("synthetic-workflow")["status"] == "PAUSED"
        assert calls == [("synthetic-workflow", ""), "closed"]


# Reuse the repository's guarded, migration-backed disposable PostgreSQL fixture.
from tests.test_postgres_orchestration import pg_database  # noqa: E402,F401


def test_postgres_real_graph_recovers_committed_ingestion_after_restart(pg_database, tmp_path, monkeypatch):
    from orchestration.service import OrchestrationService
    import app.db

    url, engine = pg_database
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(app.db, "SessionLocal", factory)
    monkeypatch.setattr(settings, "document_storage_dir", str(tmp_path / "artifacts"))
    monkeypatch.setattr(settings, "auto_pipeline_enabled", True)
    monkeypatch.setattr(settings, "nvidia_api_key", "")
    for variable in ("NVIDIA_API_KEY", "VERIFIER_API_KEY", "TYPESAFE_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    # Lose the broker notification deliberately; exercise real PostgreSQL recovery.
    monkeypatch.setattr(celery_app, "send_task", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError()))
    source = candidate()
    source.url = f"https://rbi.org.in/synthetic-{uuid.uuid4().hex}.pdf"
    for body in ("1. Evidence\nThe entity may maintain evidence.",
                 "1. Evidence\nThe entity shall maintain evidence within 30 days."):
        assert crawler.process_pdf_content(source, pdf(body)) == "ingested"
    with factory() as session:
        saved = session.execute(text("SELECT workflow_id,initial_json FROM orchestration_runs "
            "WHERE graph='regulatory' AND tenant_id='' ORDER BY created_at DESC")).mappings().all()
    target = next(row for row in saved if json.loads(row["initial_json"])["document"]["source_url"] == source.url)
    worker = OrchestrationService(database_url=url)
    try:
        worker.recover_pending()
        run = worker.status(target["workflow_id"], "")
        assert run["status"] == "PAUSED", run["result"].get("verification", run["result"].get("error"))
        assert run["result"]["ingestion"]["integration_mode"] == "real_persisted"
        assert run["result"]["verification"]["verification_mode"] == "deterministic_only"
        assert not run["result"].get("verified_change_event")
    finally:
        worker.close()
    resumed = OrchestrationService(database_url=url)
    try:
        result = resumed.resume(target["workflow_id"], {"decision": "APPROVED", "reviewer_id": "synthetic-reviewer",
            "reviewer_role": "HEAD_OF_COMPLIANCE", "authenticated": True}, "")
        assert result["status"] == "COMPLETED"
        assert resumed.list_runs(graph="assessment") == []
        # Real tenant integration: actual key authentication, saved PostgreSQL
        # profile, exact published clauses, real agents and review checkpoints.
        # All regulatory metadata/facts below are explicitly synthetic test input;
        # no model endpoint or live RBI fetch is substituted or claimed.
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app import auth_middleware
        from app.auth import create_tenant_key
        from orchestration.api import router
        from regulatory.pg_repositories import PostgresProfileRepo
        from tests.test_orchestration import profile

        tenant = "synthetic-integration-" + uuid.uuid4().hex[:12]
        with factory() as session:
            raw_key = create_tenant_key(session, tenant_id=tenant, tenant_name="Synthetic integration test",
                key_name="test-only", scopes=["orchestration:read", "orchestration:write"])
        monkeypatch.setattr(auth_middleware, "SessionLocal", factory)
        app = FastAPI()
        app.state.orchestration_service = resumed
        app.state.profile_repo = PostgresProfileRepo(factory)
        app.middleware("http")(auth_middleware.authenticate_scoped_request)
        app.include_router(router)
        headers = {"Authorization": "Bearer " + raw_key}
        published = result["verified_change_event"]
        document = result["ingestion"]["document"]
        structured = {"id": str(published["document_id"]), "title": document["title"],
            "source_url": document["source_url"], "circular_number": "SYNTHETIC-TEST-ONLY",
            "issue_date": document.get("publication_date") or "2026-01-01",
            "effective_date": "2026-02-01", "summary": "Synthetic evidence retention test",
            "is_sample_data": True, "document_scope_criteria": {"target_layers": ["NBFC-ML"]},
            "clauses": [{"clause_id": change["clause_id"], "clause_number": change["clause_id"],
                "heading": "Synthetic evidence retention", "text": change["new_text_span"],
                "criteria": {},
                "affected_business_areas": ["REPORTING_PROCESSES"], "default_severity": "HIGH",
                "recommended_action_templates": ["Synthetic: update evidence retention control"]}
                for change in published["changes"]]}
        body = {"regulatory_workflow_id": result["workflow_id"], "regulation": structured}
        with TestClient(app) as client:
            assert client.put("/v1/orchestration/profile", json=profile(tenant)).status_code == 401
            assert client.put("/v1/orchestration/profile", json=profile("other-tenant"), headers=headers).status_code == 403
            assert client.put("/v1/orchestration/profile", json=profile(tenant), headers=headers).status_code == 200
            assert PostgresProfileRepo(factory).get_profile(tenant)["id"] == tenant
            accepted = client.post("/v1/orchestration/assessments/from-regulatory", json=body, headers=headers)
            assert accepted.status_code == 202, accepted.text
            rows = client.get(f"/v1/orchestration/events/{published['event_id']}/dispatch", headers=headers).json()
            assert len(rows) == 1 and rows[0]["status"] == "DISPATCHED", rows
            workflow = rows[0]["assessment_workflow_id"]
            assessment = resumed.status(workflow, tenant)
            assert assessment["status"] == "PAUSED", assessment["result"]
            assert assessment["result"]["verification"]["verification_mode"] == "deterministic_only"
            assert assessment["result"]["integration"]["mode"] == "persisted_tenant_profile"
            assert accepted.json()["event_id"] == published["event_id"]
            assert client.post("/v1/orchestration/assessments/from-regulatory", json=body, headers=headers).status_code == 202
            assert len(resumed.list_runs(tenant_id=tenant, graph="assessment")) == 1
        resumed.close()
        restarted = OrchestrationService(database_url=url)
        try:
            approval = {"decision": "APPROVED", "reviewer_id": "synthetic-compliance",
                        "reviewer_role": "Compliance", "authenticated": True}
            drafted = restarted.resume(workflow, approval, tenant)
            assert "__interrupt__" in drafted and drafted["remediation"]["tickets"]
            assert drafted["impact"]["is_sample_data"] is True
            final = restarted.resume(workflow, {**approval, "reviewer_id": "synthetic-cro",
                                     "reviewer_role": "CRO"}, tenant)
            assert final["status"] == "PLAN_APPROVED"
            assert final["closure"]["verified_closure"] is False
            assert restarted.status(workflow, tenant)["result"]["remediation"] == final["remediation"]
            assert any(e["event_type"] == "assessment.inputs_bound" for e in restarted.history(workflow, tenant))
            assert restarted.status(workflow, "other-tenant") is None
            assert restarted.drain_dispatches(published["event_id"], tenant) == []
        finally:
            restarted.close()
    finally:
        resumed.close()


def test_postgres_automatic_fanout_multi_impact_and_operational_records(pg_database, tmp_path, monkeypatch):
    """Real PDFs/agents/PostgreSQL. No live model or official regulatory truth is claimed."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import app.db
    from app import auth_middleware
    from app.auth import create_tenant_key
    from orchestration.service import OrchestrationService
    from regulatory.pg_repositories import PostgresProfileRepo
    from tests.test_orchestration import profile
    from compliance.router import router as compliance_router
    from team3_remediation.api import router as remediation_router
    import team3_remediation.store as remediation_store
    from team3_remediation.human_review import HumanReviewAgent
    from team3_remediation.schemas import ReviewStatus

    url, engine = pg_database
    factory = sessionmaker(engine, expire_on_commit=False)
    for module in (app.db, crawler, auth_middleware, remediation_store):
        monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(settings, "document_storage_dir", str(tmp_path / "artifacts"))
    monkeypatch.setattr(settings, "auto_pipeline_enabled", True)
    monkeypatch.setattr(settings, "nvidia_api_key", "")
    for variable in ("NVIDIA_API_KEY", "VERIFIER_API_KEY", "TYPESAFE_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(celery_app, "send_task", lambda *a, **kw: None)  # Explicit lost wake-up double.
    tenant = "synthetic-auto-" + uuid.uuid4().hex[:12]
    with factory() as session:
        raw_key = create_tenant_key(session, tenant_id=tenant, tenant_name="Synthetic automatic test",
            key_name="test-only", scopes=["orchestration:read", "orchestration:write", "applicability:read", "remediation:read"])
    profiles = PostgresProfileRepo(factory)
    profiles.set_profile(tenant, profile(tenant))
    worker = OrchestrationService(database_url=url, profile_repo=profiles)
    try:
        worker.subscribe(tenant, True, profiles)
        source = candidate()
        source.url = f"https://rbi.org.in/synthetic-auto-{uuid.uuid4().hex}.pdf"
        for body in ("1. Evidence\nThe entity may maintain evidence.",
                     "1. Evidence\nThe entity shall maintain evidence within 30 days."):
            crawler.process_pdf_content(source, pdf(body))
        with factory() as session:
            pending = session.execute(text("SELECT workflow_id,initial_json FROM orchestration_runs WHERE graph='regulatory' "
                "ORDER BY created_at DESC")).mappings().all()
        workflow = next(row["workflow_id"] for row in pending
            if json.loads(row["initial_json"])["document"]["source_url"] == source.url)
        worker.execute_background(workflow, "")
        assert worker.status(workflow, "")["status"] == "PAUSED"
        published = worker.resume(workflow, {"decision": "APPROVED", "reviewer_id": "synthetic-operator",
            "reviewer_role": "HEAD_OF_COMPLIANCE", "authenticated": True}, "")
        event = published["verified_change_event"]
        rows = worker.dispatch_status(event["event_id"], tenant)
        assert rows[0]["status"] == "RETRY" and "metadata missing" in rows[0]["last_error"]
        document = published["ingestion"]["document"]
        structured = {"id": str(event["document_id"]), "title": document["title"], "source_url": document["source_url"],
            "circular_number": "SYNTHETIC-AUTO-ONLY", "issue_date": document.get("publication_date") or "2026-01-01",
            "effective_date": "2026-02-01", "summary": "Synthetic evidence retention test", "is_sample_data": True,
            "document_scope_criteria": {"target_layers": ["NBFC-ML"]},
            "clauses": [{"clause_id": c["clause_id"], "clause_number": c["clause_id"],
                "heading": "Synthetic retention test", "text": c["new_text_span"], "criteria": {},
                "affected_business_areas": ["REPORTING_PROCESSES", "INTERNAL_CONTROLS"],
                "default_severity": "HIGH", "recommended_action_templates": ["Synthetic: update retention control"]}
                for c in event["changes"]]}
        worker.register_regulation(workflow, structured, "synthetic-operator")
        worker.close()  # Lose the notification again; another worker must resolve the reference.
        worker = OrchestrationService(database_url=url, profile_repo=profiles)
        worker.recover_pending()
        rows = worker.dispatch_status(event["event_id"], tenant)
        assert rows[0]["status"] == "DISPATCHED", rows
        assessment_id = rows[0]["assessment_workflow_id"]
        paused = worker.status(assessment_id, tenant)
        assert paused["status"] == "PAUSED"
        approval = {"decision": "APPROVED", "reviewer_id": "synthetic-compliance",
                    "reviewer_role": "Compliance", "authenticated": True}
        drafted = worker.resume(assessment_id, approval, tenant)
        assert len(drafted["impact"]["impacts"]) >= 2
        assert set(drafted["remediation"]["covered_impact_ids"]) == {i["impact_id"] for i in drafted["impact"]["impacts"]}
        approved = worker.resume(assessment_id, {**approval, "reviewer_id": "synthetic-cro", "reviewer_role": "CRO"}, tenant)
        assert approved["status"] == "PLAN_APPROVED"
        remediation_id = approved["remediation"]["remediation_id"]
        app = FastAPI()
        app.state.assessment_repo = __import__("regulatory.pg_repositories", fromlist=["PostgresAssessmentRepo"]).PostgresAssessmentRepo(factory)
        app.state.audit_repo = __import__("regulatory.pg_repositories", fromlist=["PostgresAuditRepo"]).PostgresAuditRepo(factory)
        app.state.compliance_service = None
        app.state.job_manager = None
        app.middleware("http")(auth_middleware.authenticate_scoped_request)
        app.include_router(compliance_router)
        app.include_router(remediation_router)
        headers = {"Authorization": "Bearer " + raw_key}
        with TestClient(app) as client:
            check = client.get(f"/v1/compliance/checks/{assessment_id}", headers=headers)
            assert check.status_code == 200, check.text
            assert check.json()["status"] == "PENDING_REVIEW"  # Degraded model stays visible after human approval.
            assert len(check.json()["impacted_obligations"]) == len(approved["impact"]["impacts"])
            plan = client.get(f"/v1/compliance/remediate/{remediation_id}", headers=headers)
            assert plan.status_code == 200, plan.text
            assert plan.json()["review_status"] == "PENDING_APPROVAL"
            assert plan.json()["closure_verified"] is False
            assert len(plan.json()["tickets"]) == len(approved["remediation"]["tickets"])
        # Existing full operational quorum is preserved, then replay cannot erase it.
        for index, role in enumerate(plan.json()["assigned_reviewers"]):
            operational = remediation_store.record_human_decision_transactionally(
                remediation_id, tenant, HumanReviewAgent(), f"synthetic-reviewer-{index}", role,
                ReviewStatus.APPROVED, "Synthetic approval for integration test")
        assert operational.review_status == ReviewStatus.APPROVED
        worker._persist(assessment_id, tenant, approved)
        assert remediation_store.get_plan(remediation_id, tenant).review_status == ReviewStatus.APPROVED
        actions = remediation_store.create_actions_for_plan(remediation_id, tenant)
        assert len([a for a in actions if a.artifact_type == "ticket"]) == len(approved["remediation"]["tickets"])
        worker.recover_pending()
        assert len(worker.list_runs(tenant_id=tenant, graph="assessment")) == 1
    finally:
        worker.close()
