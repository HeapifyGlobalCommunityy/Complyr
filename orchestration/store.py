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
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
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
        self.conn.commit()

    def create_run(self, workflow_id: str, graph: str, tenant_id: str | None,
                   idempotency_key: str, status: str = "RUNNING") -> tuple[str, bool]:
        now = utcnow()
        tenant_key = tenant_id or ""
        try:
            self.conn.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)",
                              (workflow_id, graph, tenant_key, idempotency_key, status, None, now, now))
            self.conn.commit()
            return workflow_id, True
        except sqlite3.IntegrityError:
            row = self.conn.execute(
                "SELECT workflow_id FROM runs WHERE graph=? AND tenant_id IS ? AND idempotency_key=?",
                (graph, tenant_key, idempotency_key)).fetchone()
            return row["workflow_id"], False

    def update_run(self, workflow_id: str, status: str, result: dict[str, Any] | None = None):
        self.conn.execute("UPDATE runs SET status=?, result_json=?, updated_at=? WHERE workflow_id=?",
                          (status, json.dumps(result, default=str) if result else None, utcnow(), workflow_id))
        self.conn.commit()

    def get_run(self, workflow_id: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        sql, args = "SELECT * FROM runs WHERE workflow_id=?", [workflow_id]
        if tenant_id is not None:
            sql += " AND tenant_id=?"; args.append(tenant_id)
        row = self.conn.execute(sql, args).fetchone()
        if not row:
            return None
        data = dict(row)
        data["result"] = json.loads(data.pop("result_json")) if data["result_json"] else None
        return data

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
