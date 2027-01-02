from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from functools import wraps
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .contracts import ApprovalDecision, SCHEMA_VERSION, new_regulatory_run, utcnow
from .graphs import build_assessment_graph, build_regulatory_graph
from .store import WorkflowBusy, WorkflowStore


ROLE_ALIASES = {
    "CRO": "CHIEF_RISK_OFFICER",
    "GC": "GENERAL_COUNSEL",
    "CM": "COMPLIANCE_MANAGER",
    "COMPLIANCE": "HEAD_OF_COMPLIANCE",
}


def _normalize_role(role: str) -> str:
    cleaned = role.strip().upper().replace(" ", "_")
    return ROLE_ALIASES.get(cleaned, cleaned)


def serialized_workflow(method):
    @wraps(method)
    def locked(self, workflow_id, *args, **kwargs):
        with self.store.execution_lock(workflow_id):
            return method(self, workflow_id, *args, **kwargs)
    return locked


class OrchestrationService:
    def __init__(self, data_dir: str | Path | None = None, *, database_url: str | None = None,
                 backend: str | None = None, profile_repo=None):
        self.profile_repo = profile_repo
        self.backend = backend or ("sqlite" if data_dir is not None else os.getenv("ORCHESTRATION_BACKEND", "postgres"))
        self.pool = None
        if self.backend == "postgres":
            from app.config import settings
            from langgraph.checkpoint.postgres import PostgresSaver
            from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
            from sqlalchemy.engine import make_url
            from .pg_store import PostgresWorkflowStore

            url = make_url(database_url or settings.database_url)
            if url.get_backend_name() != "postgresql":
                raise ValueError("PostgreSQL orchestration requires a PostgreSQL database URL")
            conninfo = url.set(drivername="postgresql").render_as_string(hide_password=False)
            self.pool = ConnectionPool(conninfo, min_size=1, max_size=16, timeout=10, open=True,
                                       kwargs={"autocommit": True, "row_factory": dict_row,
                                               "prepare_threshold": 0, "connect_timeout": 5})
            try:
                self.pool.wait(timeout=10)
                self.store = PostgresWorkflowStore(self.pool)
                self.store.list_runs(limit=0)  # Fail at startup if Alembic 0010 was not deployed.
                self.store._rows("SELECT tenant_id FROM orchestration_subscriptions LIMIT 0")
                self.checkpointer = PostgresSaver(self.pool, serde=JsonPlusSerializer(
                    allowed_msgpack_modules=[("langgraph.types", "Interrupt")]))
                # Vendor migrations require autocommit (including concurrent indexes).
                # Serialize setup across API and worker processes during deployment.
                with self.pool.connection() as conn:
                    conn.execute("SELECT pg_advisory_lock(hashtextextended('complyr-checkpoint-setup',0))")
                    try:
                        self.checkpointer.setup()
                    finally:
                        conn.execute("SELECT pg_advisory_unlock(hashtextextended('complyr-checkpoint-setup',0))")
            except Exception:
                self.pool.close()
                raise  # Never silently fall back to SQLite.
        elif self.backend == "sqlite":
            root = Path(data_dir or os.getenv("ORCHESTRATION_DATA_DIR", "data/orchestration"))
            root.mkdir(parents=True, exist_ok=True)
            self.store = WorkflowStore(root / "workflows.sqlite3")
            self.checkpoint_connection = sqlite3.connect(root / "checkpoints.sqlite3", check_same_thread=False)
            self.checkpointer = SqliteSaver(self.checkpoint_connection)
        else:
            raise ValueError("ORCHESTRATION_BACKEND must be postgres or sqlite")
        self.regulatory_graph = build_regulatory_graph(self.checkpointer)
        self.assessment_graph = build_assessment_graph(self.checkpointer)

    @staticmethod
    def key(value: Any) -> str:
        return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()

    def start_regulatory(
        self,
        document: dict[str, Any],
        previous_document: dict[str, Any] | None = None,
        dispatch_targets: list[dict[str, Any]] | None = None,
        *,
        run_async: bool = False,
    ):
        initial = new_regulatory_run(document, previous_document, dispatch_targets)
        workflow_id, idem = initial["workflow_id"], initial["idempotency_key"]
        actual, created = self.store.create_run(workflow_id, "regulatory", None, idem, initial_state=initial)
        if not created:
            return self.store.get_run(actual)
        if run_async:
            return self.store.get_run(workflow_id)
        return self._run_created(workflow_id, None)

    def start_assessment(
        self,
        tenant_id: str,
        event: dict[str, Any],
        profile: dict[str, Any],
        regulation: dict[str, Any],
        *,
        run_async: bool = False,
        integration: dict[str, Any] | None = None,
    ):
        if not tenant_id or profile.get("id") != tenant_id:
            raise PermissionError("tenant_id must match the NBFC profile boundary")
        idem = self.key({"event": event["event_id"], "tenant": tenant_id})
        workflow_id = f"assess-{uuid.uuid4()}"
        initial = {"schema_version": SCHEMA_VERSION, "workflow_id": workflow_id, "tenant_id": tenant_id,
                   "idempotency_key": idem, "verified_change_event": event, "nbfc_profile": profile,
                   "regulation": regulation, "status": "RUNNING", "audit": []}
        if integration:
            initial["integration"] = integration
            initial["audit"] = [{"at": utcnow(), "event": "assessment.inputs_bound",
                "workflow_id": workflow_id, "tenant_id": tenant_id, "details": integration}]
        actual, created = self.store.create_run(workflow_id, "assessment", tenant_id, idem, initial_state=initial)
        if not created:
            existing = self.store.get_run(actual, tenant_id)
            if integration and (existing.get("initial_state") or {}).get("integration") != integration:
                raise ValueError("Existing assessment has different input provenance; it cannot be silently replaced")
            return existing
        if run_async:
            return self.store.get_run(workflow_id, tenant_id)
        return self._run_created(workflow_id, tenant_id)

    @serialized_workflow
    def _run_created(self, workflow_id, tenant_id):
        return self._execute_pending(workflow_id, tenant_id)

    @serialized_workflow
    def execute_background(self, workflow_id: str, tenant_id: str | None = None):
        """Run a queued RUNNING workflow in a background task without crashing the worker."""
        try:
            return self._execute_pending(workflow_id, tenant_id)
        except Exception:
            pass

    def _execute_pending(self, workflow_id, tenant_id):
        run = self.store.get_run(workflow_id, tenant_id)
        if not run or run["status"] != "RUNNING" or not run.get("initial_state"):
            return run
        graph = self.assessment_graph if run["graph"] == "assessment" else self.regulatory_graph
        thread_id = run.get("checkpoint_thread_id") or workflow_id
        snapshot = graph.get_state({"configurable": {"thread_id": thread_id}})
        if snapshot.values:
            # None continues a saved checkpoint instead of restarting completed agents.
            return self._invoke_and_persist(graph, workflow_id, run["tenant_id"] or None, None, thread_id=thread_id)
        return self._invoke_and_persist(graph, workflow_id, run["tenant_id"] or None,
                                        run["initial_state"], thread_id=thread_id)

    @serialized_workflow
    def retry(self, workflow_id: str, tenant_id: str | None = None):
        """Retry a FAILED workflow using its persisted initial state (new thread checkpoint)."""
        run = self.store.get_run(workflow_id, tenant_id)
        if not run:
            raise KeyError("workflow not found in tenant scope")
        if run["status"] != "FAILED":
            raise ValueError(f"Only FAILED workflows can be retried (current status: {run['status']})")
        initial = run.get("initial_state")
        if not initial:
            raise ValueError("Workflow cannot be retried because initial state was not recorded")
        retry_config_id = f"{workflow_id}-retry-{uuid.uuid4().hex[:8]}"
        self.store.reset_for_retry(workflow_id, retry_config_id)
        self.store.append_event(workflow_id, tenant_id, "workflow.retried", {"workflow_id": workflow_id, "at": utcnow()})
        graph = self.assessment_graph if run["graph"] == "assessment" else self.regulatory_graph
        return self._invoke_and_persist(graph, workflow_id, run["tenant_id"] or None, initial, thread_id=retry_config_id)

    @serialized_workflow
    def resume(self, workflow_id: str, decision: dict[str, Any], tenant_id: str | None = None):
        approval = ApprovalDecision(**decision)
        if not approval.authenticated:
            raise PermissionError("authenticated authorization is required")
        if approval.decision == "CHANGES_REQUESTED" and not approval.comments.strip():
            raise ValueError("comments are required when requesting changes")
        run = self.store.get_run(workflow_id, tenant_id)
        if not run:
            raise KeyError("workflow not found in tenant scope")
        if run["status"] != "PAUSED":
            raise ValueError(f"workflow '{workflow_id}' is not paused for review (status: {run['status']})")

        interrupts = (run.get("result") or {}).get("__interrupt__") or []
        payload = interrupts[0].get("value", {}) if interrupts and isinstance(interrupts[0], dict) else {}
        if payload.get("kind") == "REMEDIATION_PLAN_APPROVAL":
            assigned = (payload.get("remediation") or {}).get("assigned_reviewers") or []
            if assigned and _normalize_role(approval.reviewer_role) not in {_normalize_role(r) for r in assigned}:
                raise PermissionError(
                    f"reviewer role '{approval.reviewer_role}' is not authorized; expected one of {assigned}"
                )

        self.store.save_approval(workflow_id, approval.model_dump(mode="json"))
        # If the process dies after LangGraph accepts the command, periodic recovery
        # must inspect that checkpoint rather than accept the same approval again.
        self.store.update_run(workflow_id, "RUNNING", run.get("result"))
        graph = self.assessment_graph if run["graph"] == "assessment" else self.regulatory_graph
        return self._invoke_and_persist(graph, workflow_id, run["tenant_id"], Command(resume=approval.model_dump(mode="json")),
                                        thread_id=run.get("checkpoint_thread_id") or workflow_id)

    def _invoke_and_persist(
        self,
        graph: Any,
        workflow_id: str,
        tenant_id: str | None,
        payload: Any,
        *,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            result = graph.invoke(payload, {"configurable": {"thread_id": thread_id or workflow_id}})
            self._persist(workflow_id, tenant_id, result)
            if graph is self.regulatory_graph:
                self._dispatch_completed_regulatory(result)
                self._persist(workflow_id, tenant_id, result)
            return result
        except Exception as exc:
            failure_result = {
                "workflow_id": workflow_id,
                "status": "FAILED",
                "error": {
                    "stage": "orchestration",
                    "type": type(exc).__name__,
                    "message": str(exc),
                    "retryable": True,
                },
                "audit": [{"at": utcnow(), "event": "workflow.failed", "workflow_id": workflow_id,
                           "tenant_id": tenant_id, "details": {"type": type(exc).__name__, "message": str(exc)}}],
            }
            self._persist(workflow_id, tenant_id, failure_result)
            raise

    def pending_reviews(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        return self.store.list_pending_reviews(tenant_id)

    def _dispatch_completed_regulatory(self, result: dict[str, Any]):
        if result.get("status") != "COMPLETED" or not result.get("verified_change_event"):
            return
        event = result["verified_change_event"]
        for target in result.get("dispatch_targets", []):
            self.store.enqueue_dispatch(event, target)
        if result.get("ingestion", {}).get("integration_mode") == "real_persisted":
            self.store.enqueue_subscribers(event, result["workflow_id"])
        if self.store.dispatch_status(event["event_id"]):
            result["dispatch"] = self.drain_dispatches(event["event_id"])

    def _persist(self, workflow_id: str, tenant_id: str | None, result: dict[str, Any]):
        status = "PAUSED" if "__interrupt__" in result else result.get("status", "UNKNOWN")
        to_store = result
        if "__interrupt__" in result:
            to_store = {
                **result,
                "__interrupt__": [
                    item if isinstance(item, dict) else {"value": getattr(item, "value", item), "id": getattr(item, "id", None)}
                    for item in (result.get("__interrupt__") or [])
                ],
            }
        if hasattr(self.store, "persist_result"):
            self.store.persist_result(workflow_id, tenant_id, status, to_store)
            return
        self.store.update_run(workflow_id, status, to_store)
        for event in result.get("audit", []):
            self.store.append_event(workflow_id, tenant_id, event["event"], event)

    def list_runs(
        self,
        *,
        tenant_id: str | None = None,
        graph: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ):
        return self.store.list_runs(tenant_id=tenant_id, graph=graph, status=status, limit=limit, offset=offset)

    def status(self, workflow_id: str, tenant_id: str | None = None): return self.store.get_run(workflow_id, tenant_id)
    def history(self, workflow_id: str, tenant_id: str | None = None): return self.store.history(workflow_id, tenant_id)

    def close(self):
        if self.pool is not None:
            self.pool.close()
        else:
            self.checkpoint_connection.close()
            self.store.conn.close()

    def recover_pending(self, limit: int = 50):
        """Periodic worker recovery; PostgreSQL locks fence live replicas."""
        recovered = []
        for run in self.store.list_runs(status="RUNNING", limit=limit):
            try:
                self.execute_background(run["workflow_id"], run["tenant_id"] or None)
                recovered.append(run["workflow_id"])
            except ValueError:
                continue  # A live replica still owns this workflow.
        self.drain_dispatches()
        return recovered

    def dispatch(self, event: dict[str, Any], tenants: list[dict[str, Any]], regulations: dict[str, dict[str, Any]]):
        for profile in tenants:
            tenant_id = profile["id"]
            target = {"profile": profile, "regulation": regulations.get(tenant_id)}
            self.store.enqueue_dispatch(event, target)
        return self.drain_dispatches(event["event_id"])

    def enqueue_persisted_assessment(self, tenant_id: str, regulatory_workflow_id: str,
                                     regulation: dict[str, Any], profiles):
        """Explicit tenant request; immutable snapshots survive worker/API restarts.

        No implicit subscription or invented applicability criteria are introduced.
        Publication and this opt-in request are separate durable transactions.
        """
        event, target = self._persisted_target(tenant_id, regulatory_workflow_id, regulation, profiles)
        # Freeze the first accepted payload, including on RETRY. Repairing an agent
        # failure retries its workflow; changing facts cannot rewrite an event's history.
        with self.store.execution_lock(f"tenant-dispatch:{event['event_id']}:{tenant_id}"):
            existing = self.store.dispatch_payload(event["event_id"], tenant_id)
            if existing and existing.get("resolve_registered"):
                row = self.store.dispatch_status(event["event_id"], tenant_id)[0]
                self.store.freeze_dispatch(row["id"], {"event": event, **target}, explicit_request=True)
                existing = self.store.dispatch_payload(event["event_id"], tenant_id)
            if existing is not None and self.key(existing) != self.key({"event": event, **target}):
                raise ValueError("Dispatch already exists with different input snapshots; use the existing workflow for retry")
            if existing is None:
                self.store.enqueue_dispatch(event, target)
        return event["event_id"]

    def _persisted_target(self, tenant_id, regulatory_workflow_id, regulation, profiles):
        from .tenant_integration import validate_profile, validate_regulation, validated_source
        event, document = validated_source(self.store.get_run(regulatory_workflow_id, ""))
        saved = profiles.get_profile(tenant_id)
        if saved is None:
            raise ValueError("Saved NBFC profile missing; save real tenant facts before dispatch")
        profile = validate_profile(tenant_id, saved)
        regulation = validate_regulation(regulation, event, document)
        integration = {"mode": "persisted_tenant_profile", "source_workflow_id": regulatory_workflow_id,
            "profile_hash": self.key(profile), "regulation_hash": self.key(regulation),
            "regulation_input": "explicit_source_bound_submission"}
        target = {"profile": profile, "regulation": regulation, "integration": integration}
        return event, target

    def _profiles(self):
        if self.profile_repo is not None:
            return self.profile_repo
        if self.backend != "postgres":
            raise ValueError("Automatic dispatch requires an explicitly configured profile repository")
        from regulatory.pg_repositories import PostgresProfileRepo
        return PostgresProfileRepo()

    def subscribe(self, tenant_id, enabled, profiles):
        if enabled:
            from .tenant_integration import validate_profile
            saved = profiles.get_profile(tenant_id)
            if saved is None:
                raise ValueError("Save real tenant facts before enabling automatic assessments")
            validate_profile(tenant_id, saved)
        return self.store.subscribe(tenant_id, enabled)

    def register_regulation(self, workflow_id, regulation, operator):
        from .tenant_integration import validated_source, validate_regulation
        event, document = validated_source(self.store.get_run(workflow_id, ""))
        value = validate_regulation(regulation, event, document)
        with self.store.execution_lock("regulatory-input:" + workflow_id):
            saved = self.store.register_regulation(workflow_id, value, operator)
        self.store.append_event(workflow_id, None, "regulatory_input.registered",
            {"regulation_hash": self.key(value), "registered_by": saved["registered_by"],
             "registered_at": saved["created_at"], "input_origin": "explicit_operator_registration"})
        return saved

    def drain_dispatches(self, event_id: str | None = None, tenant_id: str | None = None):
        results = []
        for item in self.store.pending_dispatches(event_id, tenant_id):
            try:
                result = self._deliver_dispatch(f"dispatch:{item['id']}", item)
                if result is not None:
                    results.append(result)
            except WorkflowBusy:
                continue  # Another PostgreSQL worker owns this delivery lock.
        return results

    @serialized_workflow
    def _deliver_dispatch(self, lock_id, item):
        tenant_id = item["tenant_id"]
        current = self.store.dispatch_status(item["event_id"], tenant_id)
        if not current or current[0]["status"] not in {"PENDING", "RETRY"}:
            return None
        payload = self.store.dispatch_payload(item["event_id"], tenant_id)
        try:
            if payload.get("resolve_registered"):
                if not self.store.subscriber_active(tenant_id):
                    self.store.cancel_dispatch(item["id"])
                    return {"tenant_id": tenant_id, "outbox_id": item["id"], "status": "CANCELLED"}
                registered = self.store.registered_regulation(payload["source_workflow_id"])
                if not registered:
                    raise ValueError("Registered source-bound regulatory metadata missing; operator registration required")
                event, target = self._persisted_target(tenant_id, payload["source_workflow_id"],
                                                       registered["regulation"], self._profiles())
                self.store.freeze_dispatch(item["id"], {"event": event, **target})
                payload = self.store.dispatch_payload(event["event_id"], tenant_id)
                if payload.get("resolve_registered"):
                    raise ValueError("Subscription dispatch changed during resolution; retry required")
            if payload.get("regulation") is None:
                raise KeyError(f"regulation missing for tenant {tenant_id}")
            integration = payload.get("integration")
            if integration:
                from .tenant_integration import validated_source
                source_event, _ = validated_source(self.store.get_run(integration["source_workflow_id"], ""))
                if (integration.get("mode") != "persisted_tenant_profile" or
                        self.key(source_event) != self.key(payload["event"]) or
                        integration.get("profile_hash") != self.key(payload["profile"]) or
                        integration.get("regulation_hash") != self.key(payload["regulation"])):
                    raise ValueError("Dispatch input snapshot integrity check failed")
            result = self.start_assessment(tenant_id, payload["event"], payload["profile"], payload["regulation"],
                                           integration=integration)
            if result.get("status") == "FAILED":
                raise ValueError("Assessment failed; repair and retry the workflow before completing dispatch")
            self.store.complete_dispatch(item["id"], result["workflow_id"])
            return {"tenant_id": tenant_id, "outbox_id": item["id"], "result": result}
        except Exception as exc:
            self.store.fail_dispatch(item["id"], f"{type(exc).__name__}: {exc}")
            return {"tenant_id": tenant_id, "outbox_id": item["id"],
                    "error": {"type": type(exc).__name__, "message": str(exc)}}

    def dispatch_status(self, event_id: str, tenant_id: str | None = None):
        return self.store.dispatch_status(event_id, tenant_id)
