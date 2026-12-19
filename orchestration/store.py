from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from .contracts import utcnow


class WorkflowStore:
    """Small reliable metadata/event store. Large artifacts stay behind artifact refs."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS runs (
          workflow_id TEXT PRIMARY KEY, graph TEXT NOT NULL, tenant_id TEXT,
          idempotency_key TEXT NOT NULL, status TEXT NOT NULL, result_json TEXT,
          initial_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          UNIQUE(graph, tenant_id, idempotency_key)
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT NOT NULL,
          tenant_id TEXT, event_type TEXT NOT NULL, payload_json TEXT NOT NULL,
          payload_hash TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS approvals (
          workflow_id TEXT NOT NULL, reviewer_id TEXT NOT NULL, decision_json TEXT NOT NULL,
          created_at TEXT NOT NULL, PRIMARY KEY(workflow_id, reviewer_id, created_at)
        );
        """)
        try:
            self.conn.execute("ALTER TABLE runs ADD COLUMN initial_json TEXT")
        except sqlite3.OperationalError:
            pass
        self.conn.commit()

    def create_run(self, workflow_id: str, graph: str, tenant_id: str | None,
                   idempotency_key: str, status: str = "RUNNING",
                   initial_state: dict[str, Any] | None = None) -> tuple[str, bool]:
        now = utcnow()
        tenant_key = tenant_id or ""
        initial_raw = json.dumps(initial_state, default=str) if initial_state is not None else None
        try:
            self.conn.execute(
                "INSERT INTO runs(workflow_id, graph, tenant_id, idempotency_key, status, result_json, initial_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (workflow_id, graph, tenant_key, idempotency_key, status, None, initial_raw, now, now),
            )
            self.conn.commit()
            return workflow_id, True
        except sqlite3.IntegrityError:
            row = self.conn.execute(
                "SELECT workflow_id FROM runs WHERE graph=? AND tenant_id IS ? AND idempotency_key=?",
                (graph, tenant_key, idempotency_key)).fetchone()
            return row["workflow_id"], False

    def reset_for_retry(self, workflow_id: str):
        self.conn.execute(
            "UPDATE runs SET status='RUNNING', updated_at=? WHERE workflow_id=?",
            (utcnow(), workflow_id),
        )
        self.conn.commit()

    @staticmethod
    def _json_default(obj: Any) -> Any:
        if hasattr(obj, "value"):
            return {"value": obj.value, "id": getattr(obj, "id", None)}
        return str(obj)

    def update_run(self, workflow_id: str, status: str, result: dict[str, Any] | None = None):
        self.conn.execute("UPDATE runs SET status=?, result_json=?, updated_at=? WHERE workflow_id=?",
                          (status, json.dumps(result, default=self._json_default) if result else None, utcnow(), workflow_id))
        self.conn.commit()

    @staticmethod
    def _extract_progress(status: str, result: dict[str, Any] | None) -> dict[str, Any]:
        result = result or {}
        audit = result.get("audit") or []
        completed_stages = [
            ev.get("event", "").split(".")[0]
            for ev in audit
            if isinstance(ev, dict) and ev.get("event", "").endswith(".completed")
        ]
        interrupts = result.get("__interrupt__") or []
        interrupt_kind = None
        if interrupts:
            first = interrupts[0]
            if isinstance(first, dict):
                interrupt_kind = (first.get("value") or {}).get("kind") or first.get("kind")
            elif hasattr(first, "value") and isinstance(first.value, dict):
                interrupt_kind = first.value.get("kind")
        error = result.get("error")
        if status == "FAILED" and isinstance(error, dict):
            current_stage = error.get("stage", "orchestration")
        elif status == "PAUSED" and interrupt_kind:
            current_stage = interrupt_kind.lower()
        elif completed_stages:
            current_stage = completed_stages[-1]
        else:
            current_stage = status.lower()
        return {
            "current_stage": current_stage,
            "completed_stages": completed_stages,
            "is_paused": status == "PAUSED",
            "interrupt_kind": interrupt_kind,
            "error": error,
        }

    def _format_run(self, row: sqlite3.Row, *, include_result: bool = True) -> dict[str, Any]:
        data = dict(row)
        result_raw = data.pop("result_json", None)
        initial_raw = data.pop("initial_json", None)
        result = json.loads(result_raw) if result_raw else None
        data["progress"] = self._extract_progress(data["status"], result)
        if include_result:
            data["result"] = result
            data["initial_state"] = json.loads(initial_raw) if initial_raw else None
        return data

    def get_run(self, workflow_id: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        sql, args = "SELECT * FROM runs WHERE workflow_id=?", [workflow_id]
        if tenant_id is not None:
            sql += " AND tenant_id=?"; args.append(tenant_id)
        row = self.conn.execute(sql, args).fetchone()
        if not row:
            return None
        return self._format_run(row, include_result=True)

    def list_runs(
        self,
        *,
        tenant_id: str | None = None,
        graph: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses, args = [], []
        if tenant_id is not None:
            clauses.append("tenant_id=?"); args.append(tenant_id)
        if graph is not None:
            clauses.append("graph=?"); args.append(graph)
        if status is not None:
            clauses.append("status=?"); args.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM runs {where} ORDER BY updated_at DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        rows = self.conn.execute(sql, args).fetchall()
        return [self._format_run(r, include_result=False) for r in rows]

    def list_pending_reviews(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM runs WHERE status='PAUSED'", []
        if tenant_id is not None:
            sql += " AND tenant_id=?"; args.append(tenant_id)
        sql += " ORDER BY updated_at DESC"
        pending = []
        for row in self.conn.execute(sql, args):
            result = json.loads(row["result_json"]) if row["result_json"] else {}
            interrupts = result.get("__interrupt__") or []
            payload = interrupts[0].get("value", {}) if interrupts and isinstance(interrupts[0], dict) else (
                getattr(interrupts[0], "value", {}) if interrupts else {}
            )
            remediation = payload.get("remediation") or {}
            pending.append({
                "workflow_id": row["workflow_id"],
                "graph": row["graph"],
                "tenant_id": row["tenant_id"],
                "status": row["status"],
                "interrupt_kind": payload.get("kind"),
                "remediation_id": remediation.get("remediation_id"),
                "assigned_reviewers": remediation.get("assigned_reviewers", []),
                "decision_gate": payload.get("decision_gate"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            })
        return pending

    def append_event(self, workflow_id: str, tenant_id: str | None, event_type: str, payload: dict[str, Any]):
        raw = json.dumps(payload, sort_keys=True, default=str)
        self.conn.execute("INSERT INTO events(workflow_id,tenant_id,event_type,payload_json,payload_hash,created_at) VALUES (?,?,?,?,?,?)",
                          (workflow_id, tenant_id, event_type, raw, hashlib.sha256(raw.encode()).hexdigest(), utcnow()))
        self.conn.commit()

    def history(self, workflow_id: str, tenant_id: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM events WHERE workflow_id=?", [workflow_id]
        if tenant_id is not None:
            sql += " AND tenant_id=?"; args.append(tenant_id)
        sql += " ORDER BY id"
        return [{**dict(r), "payload": json.loads(r["payload_json"])} for r in self.conn.execute(sql, args)]

    def save_approval(self, workflow_id: str, decision: dict[str, Any]):
        self.conn.execute("INSERT INTO approvals VALUES (?,?,?,?)",
                          (workflow_id, decision["reviewer_id"], json.dumps(decision), utcnow()))
        self.conn.commit()
