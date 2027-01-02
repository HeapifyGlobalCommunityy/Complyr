"""PostgreSQL workflow metadata/outbox, preserving the SQLite store contract.

Checkpoint snapshots are managed separately by the official PostgresSaver.
All connections come from the service-owned psycopg pool.
"""
from contextlib import contextmanager
import hashlib
import json

from .contracts import utcnow
from .store import WorkflowBusy, WorkflowStore


class PostgresWorkflowStore(WorkflowStore):
    def __init__(self, pool):
        self.pool = pool

    def _rows(self, query, args=()):
        with self.pool.connection() as conn:
            return conn.execute(query, args).fetchall()

    def _write(self, query, args=()):
        with self.pool.connection() as conn:
            return conn.execute(query, args).rowcount

    @contextmanager
    def execution_lock(self, workflow_id):
        # A session lock releases on connection loss; no expiring lease can allow
        # another replica to resume the same live LangGraph thread concurrently.
        with self.pool.connection() as conn:
            acquired = conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS acquired",
                                    (workflow_id,)).fetchone()["acquired"]
            if not acquired:
                raise WorkflowBusy("workflow is already executing; retry later")
            try:
                yield
            finally:
                conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (workflow_id,))

    def create_run(self, workflow_id, graph, tenant_id, idempotency_key, status="RUNNING", initial_state=None):
        now = utcnow()
        rows = self._rows(
            "INSERT INTO orchestration_runs "
            "(workflow_id,graph,tenant_id,idempotency_key,status,initial_json,created_at,updated_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (graph,tenant_id,idempotency_key) DO NOTHING RETURNING workflow_id",
            (workflow_id, graph, tenant_id or "", idempotency_key, status,
             json.dumps(initial_state, default=str) if initial_state is not None else None, now, now),
        )
        if rows:
            return workflow_id, True
        return self._rows("SELECT workflow_id FROM orchestration_runs "
                          "WHERE graph=%s AND tenant_id=%s AND idempotency_key=%s",
                          (graph, tenant_id or "", idempotency_key))[0]["workflow_id"], False

    def reset_for_retry(self, workflow_id, thread_id=None):
        self._write("UPDATE orchestration_runs SET status='RUNNING',checkpoint_thread_id=COALESCE(%s,checkpoint_thread_id), "
                    "updated_at=%s WHERE workflow_id=%s", (thread_id, utcnow(), workflow_id))

    def update_run(self, workflow_id, status, result=None):
        self._write("UPDATE orchestration_runs SET status=%s,result_json=%s,updated_at=%s WHERE workflow_id=%s",
                    (status, json.dumps(result, default=self._json_default) if result else None, utcnow(), workflow_id))

    def persist_result(self, workflow_id, tenant_id, status, result):
        """Commit Graph A completion and its outbox together (no lost-event gap)."""
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("UPDATE orchestration_runs SET status=%s,result_json=%s,updated_at=%s WHERE workflow_id=%s",
                         (status, json.dumps(result, default=self._json_default), utcnow(), workflow_id))
            for event in result.get("audit", []):
                raw = json.dumps(event, sort_keys=True, default=str)
                conn.execute("INSERT INTO orchestration_events "
                             "(workflow_id,tenant_id,event_type,payload_json,payload_hash,created_at) VALUES (%s,%s,%s,%s,%s,%s) "
                             "ON CONFLICT (workflow_id,event_type,payload_hash) DO NOTHING",
                             (workflow_id, tenant_id, event["event"], raw, hashlib.sha256(raw.encode()).hexdigest(), utcnow()))
            if tenant_id and result.get("nbfc_profile"):
                from .projections import project_assessment
                project_assessment(conn, tenant_id, status, result)
            change = result.get("verified_change_event")
            if status == "COMPLETED" and change:
                for target in result.get("dispatch_targets", []):
                    now = utcnow()
                    conn.execute("INSERT INTO orchestration_dispatch_outbox "
                                 "(event_id,tenant_id,payload_json,status,attempts,created_at,updated_at) "
                                 "VALUES (%s,%s,%s,'PENDING',0,%s,%s) ON CONFLICT (event_id,tenant_id) DO NOTHING",
                                 (change["event_id"], target["profile"]["id"],
                                  json.dumps({"event": change, **target}, sort_keys=True, default=str), now, now))
                # Subscription references commit atomically with publication,
                # including when metadata/profile resolution must wait and retry.
                if result.get("ingestion", {}).get("integration_mode") == "real_persisted":
                    from .integration_store import enqueue_postgres_subscribers
                    enqueue_postgres_subscribers(conn, change, workflow_id)

    def get_run(self, workflow_id, tenant_id=None):
        sql = "SELECT * FROM orchestration_runs WHERE workflow_id=%s"
        args = [workflow_id]
        if tenant_id is not None:
            sql += " AND tenant_id=%s"
            args.append(tenant_id)
        rows = self._rows(sql, args)
        return self._format_run(rows[0]) if rows else None

    def list_runs(self, *, tenant_id=None, graph=None, status=None, limit=50, offset=0):
        clauses, args = [], []
        for column, value in (("tenant_id", tenant_id), ("graph", graph), ("status", status)):
            if value is not None:
                clauses.append(f"{column}=%s")  # column is from this fixed tuple, never user input
                args.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = self._rows("SELECT * FROM orchestration_runs" + where +
                          " ORDER BY updated_at DESC LIMIT %s OFFSET %s", [*args, limit, offset])
        return [self._format_run(row, include_result=False) for row in rows]

    def list_pending_reviews(self, tenant_id=None):
        runs = self._rows("SELECT * FROM orchestration_runs WHERE status='PAUSED'" +
                          (" AND tenant_id=%s" if tenant_id is not None else "") + " ORDER BY updated_at DESC",
                          (tenant_id,) if tenant_id is not None else ())
        pending = []
        for row in runs:
            result = json.loads(row["result_json"]) if row["result_json"] else {}
            interrupts = result.get("__interrupt__") or []
            payload = interrupts[0].get("value", {}) if interrupts else {}
            remediation = payload.get("remediation") or {}
            pending.append({**{k: row[k] for k in ("workflow_id", "graph", "tenant_id", "status", "created_at", "updated_at")},
                            "interrupt_kind": payload.get("kind"),
                            "remediation_id": remediation.get("remediation_id"),
                            "assigned_reviewers": remediation.get("assigned_reviewers", []),
                            "decision_gate": payload.get("decision_gate")})
        return pending

    def append_event(self, workflow_id, tenant_id, event_type, payload):
        raw = json.dumps(payload, sort_keys=True, default=str)
        self._write("INSERT INTO orchestration_events "
                    "(workflow_id,tenant_id,event_type,payload_json,payload_hash,created_at) VALUES (%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (workflow_id,event_type,payload_hash) DO NOTHING",
                    (workflow_id, tenant_id, event_type, raw, hashlib.sha256(raw.encode()).hexdigest(), utcnow()))

    def history(self, workflow_id, tenant_id=None):
        rows = self._rows("SELECT * FROM orchestration_events WHERE workflow_id=%s" +
                          (" AND tenant_id=%s" if tenant_id is not None else "") + " ORDER BY id",
                          (workflow_id, tenant_id) if tenant_id is not None else (workflow_id,))
        return [{**row, "payload": json.loads(row["payload_json"])} for row in rows]

    def save_approval(self, workflow_id, decision):
        self._write("INSERT INTO orchestration_approvals(workflow_id,reviewer_id,decision_json,created_at) "
                    "VALUES (%s,%s,%s,%s)", (workflow_id, decision["reviewer_id"], json.dumps(decision), utcnow()))

    def enqueue_dispatch(self, event, target):
        now = utcnow()
        return self._write(
            "INSERT INTO orchestration_dispatch_outbox "
            "(event_id,tenant_id,payload_json,status,attempts,created_at,updated_at) VALUES (%s,%s,%s,'PENDING',0,%s,%s) "
            "ON CONFLICT (event_id,tenant_id) DO UPDATE SET "
            "payload_json=CASE WHEN orchestration_dispatch_outbox.status='RETRY' THEN excluded.payload_json "
            "ELSE orchestration_dispatch_outbox.payload_json END, "
            "status=CASE WHEN orchestration_dispatch_outbox.status='RETRY' THEN 'PENDING' "
            "ELSE orchestration_dispatch_outbox.status END, updated_at=excluded.updated_at "
            "WHERE COALESCE(orchestration_dispatch_outbox.payload_json::jsonb #>> '{integration,mode}', '') "
            "!= 'persisted_tenant_profile'",
            (event["event_id"], target["profile"]["id"], json.dumps({"event": event, **target}, sort_keys=True, default=str), now, now),
        ) == 1

    def dispatch_payload(self, event_id, tenant_id):
        rows = self._rows("SELECT payload_json FROM orchestration_dispatch_outbox WHERE event_id=%s AND tenant_id=%s",
                          (event_id, tenant_id))
        return json.loads(rows[0]["payload_json"]) if rows else None

    def pending_dispatches(self, event_id=None, tenant_id=None):
        sql = "SELECT * FROM orchestration_dispatch_outbox WHERE status IN ('PENDING','RETRY')"
        args = []
        if event_id:
            sql += " AND event_id=%s"
            args.append(event_id)
        if tenant_id is not None:
            sql += " AND tenant_id=%s"
            args.append(tenant_id)
        return [{**row, "payload": json.loads(row["payload_json"])} for row in self._rows(
            sql + " ORDER BY CASE WHEN status='PENDING' THEN 0 ELSE 1 END, updated_at, id LIMIT 50", args)]

    def complete_dispatch(self, outbox_id, workflow_id):
        self._write("UPDATE orchestration_dispatch_outbox SET status='DISPATCHED',assessment_workflow_id=%s, "
                    "attempts=attempts+1,last_error=NULL,updated_at=%s WHERE id=%s AND status!='DISPATCHED'",
                    (workflow_id, utcnow(), outbox_id))

    def fail_dispatch(self, outbox_id, error):
        self._write("UPDATE orchestration_dispatch_outbox SET status='RETRY',attempts=attempts+1,last_error=%s, "
                    "updated_at=%s WHERE id=%s AND status!='DISPATCHED'", (error[:4000], utcnow(), outbox_id))

    def dispatch_status(self, event_id, tenant_id=None):
        return self._rows("SELECT id,event_id,tenant_id,status,attempts,assessment_workflow_id,last_error,created_at,updated_at "
                          "FROM orchestration_dispatch_outbox WHERE event_id=%s" +
                          (" AND tenant_id=%s" if tenant_id is not None else "") + " ORDER BY id",
                          (event_id, tenant_id) if tenant_id is not None else (event_id,))
