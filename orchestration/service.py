from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .contracts import ApprovalDecision, SCHEMA_VERSION
from .graphs import build_assessment_graph, build_regulatory_graph
from .store import WorkflowStore


class OrchestrationService:
    def __init__(self, data_dir: str | Path = "data/orchestration"):
        root = Path(data_dir); root.mkdir(parents=True, exist_ok=True)
        self.store = WorkflowStore(root / "workflows.sqlite3")
        self.checkpoint_connection = sqlite3.connect(root / "checkpoints.sqlite3", check_same_thread=False)
        self.checkpointer = SqliteSaver(self.checkpoint_connection)
        self.regulatory_graph = build_regulatory_graph(self.checkpointer)
        self.assessment_graph = build_assessment_graph(self.checkpointer)

    @staticmethod
    def key(value: Any) -> str:
        return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()

    def start_regulatory(self, document: dict[str, Any], previous_document: dict[str, Any] | None = None):
        idem = self.key({"document": document.get("content_hash"), "previous": (previous_document or {}).get("content_hash")})
        workflow_id = f"reg-{uuid.uuid4()}"
        actual, created = self.store.create_run(workflow_id, "regulatory", None, idem)
        if not created: return self.store.get_run(actual)
        initial = {"schema_version": SCHEMA_VERSION, "workflow_id": workflow_id, "idempotency_key": idem,
                   "document": document, "previous_document": previous_document, "status": "RUNNING", "audit": []}
        result = self.regulatory_graph.invoke(initial, {"configurable": {"thread_id": workflow_id}})
        self._persist(workflow_id, None, result)
        return result

    def start_assessment(self, tenant_id: str, event: dict[str, Any], profile: dict[str, Any], regulation: dict[str, Any]):
        if not tenant_id or profile.get("id") != tenant_id:
            raise PermissionError("tenant_id must match the NBFC profile boundary")
        idem = self.key({"event": event["event_id"], "tenant": tenant_id})
        workflow_id = f"assess-{uuid.uuid4()}"
        actual, created = self.store.create_run(workflow_id, "assessment", tenant_id, idem)
        if not created: return self.store.get_run(actual, tenant_id)
        initial = {"schema_version": SCHEMA_VERSION, "workflow_id": workflow_id, "tenant_id": tenant_id,
                   "idempotency_key": idem, "verified_change_event": event, "nbfc_profile": profile,
                   "regulation": regulation, "status": "RUNNING", "audit": []}
        result = self.assessment_graph.invoke(initial, {"configurable": {"thread_id": workflow_id}})
        self._persist(workflow_id, tenant_id, result)
        return result

    def resume(self, workflow_id: str, decision: dict[str, Any], tenant_id: str | None = None):
        approval = ApprovalDecision(**decision)
        if not approval.authenticated:
            raise PermissionError("authenticated authorization is required")
        run = self.store.get_run(workflow_id, tenant_id)
        if not run: raise KeyError("workflow not found in tenant scope")
        self.store.save_approval(workflow_id, approval.model_dump(mode="json"))
        graph = self.assessment_graph if run["graph"] == "assessment" else self.regulatory_graph
        result = graph.invoke(Command(resume=approval.model_dump(mode="json")), {"configurable": {"thread_id": workflow_id}})
        self._persist(workflow_id, run["tenant_id"], result)
        return result

    def _persist(self, workflow_id: str, tenant_id: str | None, result: dict[str, Any]):
        status = "PAUSED" if "__interrupt__" in result else result.get("status", "UNKNOWN")
        self.store.update_run(workflow_id, status, result)
        for event in result.get("audit", []):
            self.store.append_event(workflow_id, tenant_id, event["event"], event)

    def status(self, workflow_id: str, tenant_id: str | None = None): return self.store.get_run(workflow_id, tenant_id)
    def history(self, workflow_id: str, tenant_id: str | None = None): return self.store.history(workflow_id, tenant_id)

    def close(self):
        self.checkpoint_connection.close()
        self.store.conn.close()

    def dispatch(self, event: dict[str, Any], tenants: list[dict[str, Any]], regulations: dict[str, dict[str, Any]]):
        results = []
        for item in tenants:
            tenant_id = item["id"]
            try:
                results.append({"tenant_id": tenant_id, "result": self.start_assessment(tenant_id, event, item, regulations[tenant_id])})
            except Exception as exc:
                results.append({"tenant_id": tenant_id, "error": {"type": type(exc).__name__, "message": str(exc)}})
        return results
