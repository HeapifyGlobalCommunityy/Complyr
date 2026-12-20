"""Durable queue contracts on SQLite and, when configured, real PostgreSQL.

COMPLYR_TEST_DATABASE_URL must name a disposable database: these tests create
and remove the background-job table, never use the application database.
"""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker

from compliance.models import ComplianceCheckRequest
from regulatory.job_manager import PostgresJobManager
from regulatory.models import JobStatus
from regulatory.orm_models import RegBackgroundJobRecord as Record
from tests.test_regulatory_api import make_app


@pytest.fixture(params=["sqlite", "postgres"])
def queue_db(request, tmp_path):
    url = os.getenv("COMPLYR_TEST_DATABASE_URL") if request.param == "postgres" else f"sqlite:///{tmp_path / 'jobs.db'}"
    if not url:
        pytest.skip("COMPLYR_TEST_DATABASE_URL not set")
    engine = create_engine(url)
    if request.param == "postgres" and not (engine.url.database or "").startswith("complyr_test"):
        pytest.fail("Durable-job tests require a disposable complyr_test* database")
    Record.__table__.create(engine, checkfirst=True)
    with engine.begin() as conn:
        conn.execute(Record.__table__.delete())
    yield sessionmaker(bind=engine, expire_on_commit=False), engine
    Record.__table__.drop(engine)
    engine.dispose()


def body():
    return ComplianceCheckRequest(product="loan", journey="onboarding", customer_type="retail",
                                  nbfc_layer="middle_layer")


def enqueue(sf, notifier=lambda: None):
    return asyncio.run(PostgresJobManager(sf, notifier).submit_check("tenant-a", body()))


def test_committed_request_survives_broker_failure_and_api_restart(queue_db):
    sf, _ = queue_db

    def unavailable():
        raise ConnectionError("broker unavailable")

    job = enqueue(sf, unavailable)
    restarted = PostgresJobManager(sf)
    assert restarted.get("tenant-a", job.job_id).status == JobStatus.queued
    assert restarted.get("tenant-b", job.job_id) is None
    assert restarted.list("tenant-b") == []
    claimed, _, payload = restarted.claim()
    assert claimed.job_id == job.job_id
    assert payload == body().model_dump(mode="json")


def test_worker_completion_and_duplicate_delivery(queue_db):
    sf, _ = queue_db
    job = enqueue(sf)
    calls = []

    class Service:
        async def check(self, tenant_id, request, *, check_id):
            calls.append((tenant_id, request, check_id))
            return SimpleNamespace(check_id=check_id)

    worker = PostgresJobManager(sf)
    assert asyncio.run(worker.run_one(Service()))
    assert not asyncio.run(PostgresJobManager(sf).run_one(Service()))
    completed = PostgresJobManager(sf).get("tenant-a", job.job_id)
    assert completed.status == JobStatus.succeeded
    assert completed.result_id == f"check_{job.job_id}"
    assert completed.started_at and completed.completed_at
    assert completed.progress["persistence"] == 100
    assert len(calls) == 1


def test_worker_crash_recovery_and_stale_completion_fencing(queue_db):
    sf, _ = queue_db
    job = enqueue(sf)
    worker = PostgresJobManager(sf)
    stale_job, stale_token, _ = worker.claim()
    assert PostgresJobManager(sf).claim() is None
    with sf() as session:
        session.execute(update(Record).where(Record.job_id == job.job_id).values(
            lease_until=datetime.now(timezone.utc) - timedelta(seconds=1)))
        session.commit()
    recovered, new_token, _ = PostgresJobManager(sf).claim()
    assert recovered.job_id == job.job_id and new_token != stale_token
    stale_job.status = JobStatus.failed
    assert not worker.finish(stale_job, stale_token)
    recovered.status = JobStatus.succeeded
    assert worker.finish(recovered, new_token)
    assert worker.get("tenant-a", job.job_id).status == JobStatus.succeeded


def test_handler_errors_are_persisted_without_private_details(queue_db):
    sf, _ = queue_db
    job = enqueue(sf)

    class Broken:
        async def check(self, *args, **kwargs):
            raise RuntimeError("private database credentials")

    asyncio.run(PostgresJobManager(sf).run_one(Broken()))
    result = PostgresJobManager(sf).get("tenant-a", job.job_id)
    assert result.status == JobStatus.failed
    assert result.error == "Job could not be completed"
    assert "private" not in result.model_dump_json()


def test_api_contract_and_tenant_scope_survive_manager_recreation(queue_db):
    sf, _ = queue_db
    app = make_app()
    app.state.job_manager = PostgresJobManager(sf, lambda: None)
    client = TestClient(app)
    response = client.post("/v1/compliance/check?async=true", json=body().model_dump(mode="json"))
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    app.state.job_manager = PostgresJobManager(sf)
    result = client.get(f"/v1/jobs/{job_id}")
    assert result.status_code == 200
    assert result.json()["status"] == "queued"
    assert result.json()["job_type"] == "compliance_check"
    assert client.get(f"/v1/jobs/{job_id}", headers={"X-Tenant-ID": "tenant-b"}).status_code == 404


def test_postgres_replicas_claim_distinct_jobs(queue_db):
    sf, engine = queue_db
    if engine.dialect.name != "postgresql":
        pytest.skip("SKIP LOCKED concurrency requires PostgreSQL")
    jobs = [enqueue(sf) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(lambda _: PostgresJobManager(sf).claim(), range(4)))
    assert {claim[0].job_id for claim in claims} == {job.job_id for job in jobs}
    assert PostgresJobManager(sf).claim() is None


def test_celery_wakeup_and_periodic_recovery_are_wired(monkeypatch):
    from app.celery_app import celery_app
    from app.tasks import run_background_check_task
    import compliance.service as services

    assert celery_app.conf.beat_schedule["recover-background-checks"]["schedule"] == 30.0
    monkeypatch.setattr(services, "build_production_service", lambda: object())
    calls = []

    async def processed(self, service):
        return True

    monkeypatch.setattr(PostgresJobManager, "run_one", processed)
    monkeypatch.setattr(celery_app, "send_task", lambda name: calls.append(name))
    assert run_background_check_task.run() == {"processed": True}
    assert calls == ["app.tasks.run_background_check_task"]


def test_persisted_result_is_reused_after_worker_crash(queue_db):
    from compliance.assessment_generator import LocalRuleAssessmentGenerator
    from compliance.service import ComplianceService
    from regulatory.pg_repositories import (
        PostgresAssessmentRepo, PostgresAuditRepo, PostgresProfileRepo, PostgresRegulationRepo,
    )
    from regulatory.orm_models import (
        RegAssessmentRecord, RegAuditEventRecord, RegTenantProfileRecord,
        RegRegulationRecord, RegObligationRecord,
    )
    from verifier_agent.verifier.agent import VerifierAgent
    from tests.test_compliance_pipeline import Corpus, Graph, TestVerifierLLM

    sf, engine = queue_db
    tables = [r.__table__ for r in (RegAssessmentRecord, RegAuditEventRecord, RegTenantProfileRecord,
                                   RegRegulationRecord, RegObligationRecord)]
    for table in tables:
        table.create(engine, checkfirst=True)
    try:
        service = ComplianceService(
            LocalRuleAssessmentGenerator(PostgresRegulationRepo(sf)),
            lambda _: VerifierAgent(Corpus(), Graph(), TestVerifierLLM()),
            PostgresAssessmentRepo(sf), PostgresAuditRepo(sf), PostgresProfileRepo(sf),
            claims_enabled=False,  # Explicit offline mode, never a live model assertion.
        )
        job = enqueue(sf)
        worker = PostgresJobManager(sf)
        claimed, _, _ = worker.claim()
        saved = asyncio.run(service.check("tenant-a", body(), check_id=f"check_{job.job_id}"))
        assert saved.human_review_required
        events_before = len(service.audits.list_events("tenant-a"))
        # Simulate death after assessment save but before job completion.
        with sf() as session:
            session.execute(update(Record).where(Record.job_id == claimed.job_id).values(
                lease_until=datetime.now(timezone.utc) - timedelta(seconds=1)))
            session.commit()

        def no_regeneration(*args):
            raise AssertionError("Persisted result must not be regenerated")

        service.generator.generate = no_regeneration
        assert asyncio.run(PostgresJobManager(sf).run_one(service))
        assert worker.get("tenant-a", job.job_id).result_id == saved.check_id
        assert len(service.audits.list_events("tenant-a")) == events_before
        assert len(service.assessments.list("tenant-a")) == 1
        different_request = body().model_copy(update={"product": "different"})
        with pytest.raises(ValueError, match="different request"):
            asyncio.run(service.check("tenant-a", different_request, check_id=saved.check_id))
    finally:
        for table in reversed(tables):
            table.drop(engine)
