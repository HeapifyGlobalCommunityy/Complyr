from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .contracts import ApprovalDecision, SCHEMA_VERSION, utcnow
from .graphs import build_assessment_graph, build_regulatory_graph
from .store import WorkflowStore


ROLE_ALIASES = {
    "CRO": "CHIEF_RISK_OFFICER",
    "GC": "GENERAL_COUNSEL",
    "CM": "COMPLIANCE_MANAGER",
    "COMPLIANCE": "HEAD_OF_COMPLIANCE",
}


def _normalize_role(role: str) -> str:
    cleaned = role.strip().upper().replace(" ", "_")
    return ROLE_ALIASES.get(cleaned, cleaned)


class OrchestrationService:
    def __init__(self, data_dir: str | Path | None = None):
        root = Path(data_dir or os.getenv("ORCHESTRATION_DATA_DIR", "data/orchestration"))
        root.mkdir(parents=True, exist_ok=True)
        self.store = WorkflowStore(root / "workflows.sqlite3")
        self.checkpoint_connection = sqlite3.connect(root / "checkpoints.sqlite3", check_same_thread=False)
        self.checkpointer = SqliteSaver(self.checkpoint_connection)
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
        idem = self.key({"document": document.get("content_hash"), "previous": (previous_document or {}).get("content_hash")})
        workflow_id = f"reg-{uuid.uuid4()}"
        initial = {"schema_version": SCHEMA_VERSION, "workflow_id": workflow_id, "idempotency_key": idem,
                   "document": document, "previous_document": previous_document,
                   "dispatch_targets": dispatch_targets or [], "status": "RUNNING", "audit": []}
        actual, created = self.store.create_run(workflow_id, "regulatory", None, idem, initial_state=initial)
        if not created:
            return self.store.get_run(actual)
        if run_async:
            return self.store.get_run(workflow_id)
        return self._invoke_and_persist(self.regulatory_graph, workflow_id, None, initial)

    def start_assessment(
        self,
        tenant_id: str,
        event: dict[str, Any],
        profile: dict[str, Any],
        regulation: dict[str, Any],
        *,
        run_async: bool = False,
    ):
        if not tenant_id or profile.get("id") != tenant_id:
            raise PermissionError("tenant_id must match the NBFC profile boundary")
        idem = self.key({"event": event["event_id"], "tenant": tenant_id})
        workflow_id = f"assess-{uuid.uuid4()}"
        initial = {"schema_version": SCHEMA_VERSION, "workflow_id": workflow_id, "tenant_id": tenant_id,
                   "idempotency_key": idem, "verified_change_event": event, "nbfc_profile": profile,
                   "regulation": regulation, "status": "RUNNING", "audit": []}
        actual, created = self.store.create_run(workflow_id, "assessment", tenant_id, idem, initial_state=initial)
        if not created:
            return self.store.get_run(actual, tenant_id)
        if run_async:
            return self.store.get_run(workflow_id, tenant_id)
        return self._invoke_and_persist(self.assessment_graph, workflow_id, tenant_id, initial)

    def execute_background(self, workflow_id: str, tenant_id: str | None = None):
        """Run a queued RUNNING workflow in a background task without crashing the worker."""
        run = self.store.get_run(workflow_id, tenant_id)
        if not run or run["status"] != "RUNNING" or not run.get("initial_state"):
            return
        graph = self.assessment_graph if run["graph"] == "assessment" else self.regulatory_graph
        try:
            self._invoke_and_persist(graph, workflow_id, tenant_id, run["initial_state"])
        except Exception:
            pass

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
        self.store.reset_for_retry(workflow_id)
        self.store.append_event(workflow_id, tenant_id, "workflow.retried", {"workflow_id": workflow_id, "at": utcnow()})
        graph = self.assessment_graph if run["graph"] == "assessment" else self.regulatory_graph
        retry_config_id = f"{workflow_id}-retry-{uuid.uuid4().hex[:8]}"
        return self._invoke_and_persist(graph, workflow_id, run["tenant_id"] or None, initial, thread_id=retry_config_id)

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
        graph = self.assessment_graph if run["graph"] == "assessment" else self.regulatory_graph
        return self._invoke_and_persist(graph, workflow_id, run["tenant_id"], Command(resume=approval.model_dump(mode="json")))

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
        if result.get("dispatch_targets"):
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
        self.checkpoint_connection.close()
        self.store.conn.close()

    def dispatch(self, event: dict[str, Any], tenants: list[dict[str, Any]], regulations: dict[str, dict[str, Any]]):
        for profile in tenants:
            tenant_id = profile["id"]
            target = {"profile": profile, "regulation": regulations.get(tenant_id)}
            self.store.enqueue_dispatch(event, target)
        return self.drain_dispatches(event["event_id"])

    def drain_dispatches(self, event_id: str | None = None, tenant_id: str | None = None):
        results = []
        for item in self.store.pending_dispatches(event_id, tenant_id):
            payload, tenant_id = item["payload"], item["tenant_id"]
            try:
                if payload.get("regulation") is None:
                    raise KeyError(f"regulation missing for tenant {tenant_id}")
                result = self.start_assessment(tenant_id, payload["event"], payload["profile"], payload["regulation"])
                self.store.complete_dispatch(item["id"], result["workflow_id"])
                results.append({"tenant_id": tenant_id, "outbox_id": item["id"], "result": result})
            except Exception as exc:
                self.store.fail_dispatch(item["id"], f"{type(exc).__name__}: {exc}")
                results.append({"tenant_id": tenant_id, "outbox_id": item["id"],
                                "error": {"type": type(exc).__name__, "message": str(exc)}})
        return results

    def dispatch_status(self, event_id: str, tenant_id: str | None = None):
        return self.store.dispatch_status(event_id, tenant_id)
