"""Real PostgreSQL persistence tests, with explicit offline agent-contract inputs.

No external model endpoint is used or claimed by this suite.
"""
import os
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.config import settings
from orchestration.service import OrchestrationService
from tests.test_orchestration import event, profile, regulation


@pytest.fixture(scope="module")
def pg_database():
    url = os.getenv("COMPLYR_TEST_DATABASE_URL")
    if not url:
        pytest.skip("COMPLYR_TEST_DATABASE_URL not set")
    engine = create_engine(url)
    if not (engine.url.database or "").startswith("complyr_test"):
        pytest.fail("Requires disposable complyr_test* database")
    previous = settings.database_url
    settings.database_url = url
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")
    try:
        yield url, engine
    finally:
        command.downgrade(cfg, "base")
        settings.database_url = previous
        engine.dispose()


@pytest.fixture
def services(pg_database, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    url, engine = pg_database
    with engine.begin() as conn:
        for table in ("orchestration_regulatory_inputs", "orchestration_subscriptions", "orchestration_events",
                      "orchestration_approvals", "orchestration_dispatch_outbox", "orchestration_runs"):
            conn.execute(text(f"DELETE FROM {table}"))
    opened = []

    def create():
        service = OrchestrationService(database_url=url, backend="postgres")
        opened.append(service)
        return service

    yield create
    for service in opened:
        service.close()


def approve(service, workflow_id, *, role="Compliance", reviewer="u1", tenant="tenant-a"):
    return service.resume(workflow_id, {"decision": "APPROVED", "reviewer_id": reviewer,
        "reviewer_role": role, "authenticated": True}, tenant)


def document():
    return {"document_id": "contract-doc", "version_id": "v2", "title": "Offline contract input",
            "content_hash": "postgres-contract-new", "artifact_ref": "artifact://test/contract",
            "semantic_changes": [{"new_text_span": "shall maintain evidence", "citation": "rbi:contract-doc#7.2",
                                  "requires_human_review": False}]}


def test_restart_retains_checkpoint_review_authorization_and_history(services):
    first = services()
    paused = first.start_assessment("tenant-a", event(), profile(), regulation())
    workflow_id = paused["workflow_id"]
    assert first.status(workflow_id, "tenant-a")["status"] == "PAUSED"
    first.close()
    second = services()
    assert second.status(workflow_id, "tenant-b") is None
    assert second.pending_reviews("tenant-b") == []
    assert second.pending_reviews("tenant-a")[0]["workflow_id"] == workflow_id
    assert "__interrupt__" in approve(second, workflow_id)
    with pytest.raises(PermissionError):
        approve(second, workflow_id, role="Developer")
    second.close()
    third = services()
    result = approve(third, workflow_id, role="CRO", reviewer="u2")
    assert result["status"] == "PLAN_APPROVED"
    assert result["closure"]["verified_closure"] is False
    assert third.history(workflow_id, "tenant-a")
    assert third.history(workflow_id, "tenant-b") == []
    with pytest.raises(ValueError, match="not paused"):
        approve(third, workflow_id, role="CRO", reviewer="u2")


def test_graph_a_dispatch_survives_restart_without_duplicate_assessments(services):
    service = services()
    previous = {"content_hash": "old", "artifact_ref": "artifact://old"}
    result = service.start_regulatory(document(), previous, [{"profile": profile(), "regulation": regulation()}])
    assert result["status"] == "COMPLETED"
    event_id = result["verified_change_event"]["event_id"]
    service.close()
    restored = services()
    assert restored.start_regulatory(document(), previous)["workflow_id"] == result["workflow_id"]
    assert restored.dispatch(result["verified_change_event"], [profile()], {"tenant-a": regulation()}) == []
    assert restored.dispatch_status(event_id, "tenant-b") == []
    assert restored.dispatch_status(event_id, "tenant-a")[0]["status"] == "DISPATCHED"
    assert len(restored.list_runs(tenant_id="tenant-a", graph="assessment")) == 1


def test_failed_outbox_payload_can_be_repaired_after_restart(services):
    service = services()
    service.dispatch(event(), [profile()], {})
    assert service.dispatch_status(event()["event_id"])[0]["status"] == "RETRY"
    service.close()
    restored = services()
    restored.dispatch(event(), [profile()], {"tenant-a": regulation()})
    rows = restored.dispatch_status(event()["event_id"])
    assert len(rows) == 1 and rows[0]["status"] == "DISPATCHED"


def test_queued_work_is_recovered_by_another_service(services):
    service = services()
    queued = service.start_assessment("tenant-a", event(), profile(), regulation(), run_async=True)
    assert queued["status"] == "RUNNING"
    service.close()
    worker = services()
    assert worker.recover_pending() == [queued["workflow_id"]]
    assert worker.status(queued["workflow_id"], "tenant-a")["status"] == "PAUSED"
    assert worker.recover_pending() == []


def test_checkpoint_recovers_after_metadata_write_crash(services, monkeypatch):
    service = services()
    queued = service.start_assessment("tenant-a", event(), profile(), regulation(), run_async=True)
    workflow_id = queued["workflow_id"]
    run = service.status(workflow_id, "tenant-a")
    # Graph saves a checkpoint, then the API dies before updating metadata.
    service.assessment_graph.invoke(run["initial_state"], {"configurable": {"thread_id": workflow_id}})
    service.close()
    restored = services()
    restored.recover_pending()
    assert restored.status(workflow_id, "tenant-a")["status"] == "PAUSED"
    assert "__interrupt__" in approve(restored, workflow_id)


def test_retry_thread_is_persisted_and_can_resume_after_restart(services, monkeypatch):
    import orchestration.adapters as adapters

    service = services()
    original = adapters.ImpactAdapter.invoke
    monkeypatch.setattr(adapters.ImpactAdapter, "invoke", lambda *a, **kw: (_ for _ in ()).throw(ValueError("bad output")))
    failed = service.start_assessment("tenant-a", event(), profile(), regulation())
    assert failed["status"] == "FAILED"
    monkeypatch.setattr(adapters.ImpactAdapter, "invoke", original)
    retried = service.retry(failed["workflow_id"], "tenant-a")
    assert "__interrupt__" in retried
    assert service.status(failed["workflow_id"], "tenant-a")["checkpoint_thread_id"] != failed["workflow_id"]
    service.close()
    restored = services()
    assert "__interrupt__" in approve(restored, failed["workflow_id"])
    assert approve(restored, failed["workflow_id"], role="CRO", reviewer="u2")["status"] == "PLAN_APPROVED"


def test_database_uniqueness_prevents_replica_duplicate_runs_and_events(services):
    first, second = services(), services()
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(lambda svc: svc.start_assessment("tenant-a", event(), profile(), regulation(), run_async=True),
                             (first, second)))
    assert runs[0]["workflow_id"] == runs[1]["workflow_id"]
    workflow_id = runs[0]["workflow_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda svc: svc.store.append_event(workflow_id, "tenant-a", "test", {"same": True}),
                      (first, second)))
    assert len(first.history(workflow_id, "tenant-a")) == 1
    with first.store.execution_lock(workflow_id):
        with pytest.raises(ValueError, match="already executing"):
            second.execute_background(workflow_id, "tenant-a")
    second.execute_background(workflow_id, "tenant-a")
    assert first.status(workflow_id, "tenant-a")["status"] == "PAUSED"


def test_unknown_backend_and_wrong_database_fail_closed(tmp_path):
    with pytest.raises(ValueError):
        OrchestrationService(tmp_path, backend="typo")
    with pytest.raises(ValueError, match="PostgreSQL"):
        OrchestrationService(database_url="sqlite://", backend="postgres")


def test_completion_and_outbox_are_atomic_and_worker_drains_after_crash(services, monkeypatch):
    service = services()
    monkeypatch.setattr(service, "_dispatch_completed_regulatory", lambda result: None)
    result = service.start_regulatory(document(), None, [{"profile": profile(), "regulation": regulation()}])
    event_id = result["verified_change_event"]["event_id"]
    assert service.status(result["workflow_id"])["status"] == "COMPLETED"
    assert service.dispatch_status(event_id)[0]["status"] == "PENDING"
    service.close()
    worker = services()
    worker.recover_pending()
    assert worker.dispatch_status(event_id)[0]["status"] == "DISPATCHED"
    assert len(worker.list_runs(tenant_id="tenant-a", graph="assessment")) == 1


def test_outbox_error_rolls_back_completion_and_audit(services):
    service = services()
    workflow_id, _ = service.store.create_run("atomic-test", "regulatory", None, "atomic")
    with pytest.raises(KeyError):
        service.store.persist_result(workflow_id, None, "COMPLETED", {
            "audit": [{"event": "published", "at": "test"}],
            "verified_change_event": event(), "dispatch_targets": [{}],
        })
    assert service.status(workflow_id)["status"] == "RUNNING"
    assert service.history(workflow_id) == []
    assert service.dispatch_status(event()["event_id"]) == []


def test_completed_graph_checkpoint_recovers_metadata_and_dispatch(services):
    service = services()
    queued = service.start_regulatory(document(), None, [{"profile": profile(), "regulation": regulation()}], run_async=True)
    workflow_id = queued["workflow_id"]
    result = service.regulatory_graph.invoke(queued["initial_state"], {"configurable": {"thread_id": workflow_id}})
    assert result["status"] == "COMPLETED"
    service.close()
    worker = services()
    worker.recover_pending()
    assert worker.status(workflow_id)["status"] == "COMPLETED"
    assert worker.dispatch_status(result["verified_change_event"]["event_id"])[0]["status"] == "DISPATCHED"


def test_recovery_task_uses_application_postgres_and_closes_resources(services, monkeypatch):
    from app.tasks import recover_orchestration_task
    from app.celery_app import celery_app
    import orchestration.service as module

    first = services()
    queued = first.start_assessment("tenant-a", event(), profile(), regulation(), run_async=True)
    monkeypatch.setattr(module, "OrchestrationService", services)
    result = recover_orchestration_task.run()
    assert result["recovered"] == [queued["workflow_id"]]
    assert first.status(queued["workflow_id"], "tenant-a")["status"] == "PAUSED"
    assert celery_app.conf.beat_schedule["recover-orchestration"]["schedule"] == 30.0


def test_failed_assessment_is_not_silently_marked_dispatched(services, monkeypatch):
    import orchestration.adapters as adapters

    service = services()
    original = adapters.ImpactAdapter.invoke
    monkeypatch.setattr(adapters.ImpactAdapter, "invoke", lambda *a, **kw: (_ for _ in ()).throw(ValueError("bad output")))
    service.dispatch(event(), [profile()], {"tenant-a": regulation()})
    assert service.dispatch_status(event()["event_id"])[0]["status"] == "RETRY"
    failed = service.list_runs(tenant_id="tenant-a", status="FAILED")[0]
    monkeypatch.setattr(adapters.ImpactAdapter, "invoke", original)
    service.retry(failed["workflow_id"], "tenant-a")
    service.drain_dispatches()
    assert service.dispatch_status(event()["event_id"])[0]["status"] == "DISPATCHED"


def test_dispatch_lock_fences_other_replicas_without_poisoning_attempts(services):
    first, second = services(), services()
    first.store.enqueue_dispatch(event(), {"profile": profile(applicable=False), "regulation": regulation()})
    row = first.dispatch_status(event()["event_id"])[0]
    with first.store.execution_lock(f"dispatch:{row['id']}"):
        assert second.drain_dispatches() == []
    assert first.dispatch_status(event()["event_id"])[0]["attempts"] == 0
    first.drain_dispatches()
    assert first.dispatch_status(event()["event_id"])[0]["status"] == "DISPATCHED"
    assert len(first.list_runs(tenant_id="tenant-a", graph="assessment")) == 1


def test_operational_projection_failure_rolls_back_run_audit_and_check(services, pg_database):
    """Explicit malformed plan contract exercises transactional rollback, not live agents."""
    _, engine = pg_database
    service = services()
    workflow, _ = service.store.create_run("projection-rollback", "assessment", "tenant-a", "projection-rollback")
    state = {"workflow_id": workflow, "idempotency_key": "projection-rollback", "verified_change_event": event(),
             "nbfc_profile": profile(), "regulation": regulation(),
             "integration": {"mode": "persisted_tenant_profile"}, "applicability": {"confidence_score": 0.99},
             "remediation": {"remediation_id": "malformed-projection"},
             "audit": [{"event": "synthetic.projection", "at": "2026-01-01T00:00:00+00:00"}]}
    with pytest.raises(ValueError):
        service.store.persist_result(workflow, "tenant-a", "PLAN_APPROVED", state)
    assert service.status(workflow, "tenant-a")["status"] == "RUNNING"
    assert service.history(workflow, "tenant-a") == []
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM reg_assessments WHERE tenant_id='tenant-a' AND check_id=:id"),
                            {"id": workflow}).scalar_one() == 0


def test_fresh_python_process_can_resume_saved_review(pg_database, services):
    url, _ = pg_database
    env = {**os.environ, "DATABASE_URL": url, "ORCHESTRATION_BACKEND": "postgres"}
    env.pop("TYPESAFE_API_KEY", None)
    prefix = ("import json; from orchestration.service import OrchestrationService; "
              "from tests.test_orchestration import event,profile,regulation; s=OrchestrationService(); ")
    first = subprocess.run([sys.executable, "-c", prefix +
        "r=s.start_assessment('tenant-a',dict(event(),event_id='process-restart'),profile(),regulation()); "
        "print(json.dumps({'workflow_id':r['workflow_id'],'paused':'__interrupt__' in r})); s.close()"],
        env=env, check=True, capture_output=True, text=True, timeout=30)
    saved = json.loads(first.stdout.strip())
    assert saved["paused"]
    second = subprocess.run([sys.executable, "-c", prefix +
        f"r=s.resume({saved['workflow_id']!r},dict(decision='APPROVED',reviewer_id='new-process',"
        "reviewer_role='Compliance',authenticated=True),'tenant-a'); "
        "print(json.dumps({'paused':'__interrupt__' in r})); s.close()"],
        env=env, check=True, capture_output=True, text=True, timeout=30)
    assert json.loads(second.stdout.strip())["paused"]
