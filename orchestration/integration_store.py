"""Shared registry contract; PostgreSQL remains the production worker backend."""
import json

from .contracts import utcnow


class IntegrationStore:
    def _integration_query(self, sql, args=(), *, write=False):
        if hasattr(self, "pool"):
            return self._write(sql, args) if write else self._rows(sql, args)
        cursor = self.conn.execute(sql.replace("%s", "?"), args)
        if write:
            self.conn.commit()
            return cursor.rowcount
        return [dict(row) for row in cursor.fetchall()]

    def subscription(self, tenant_id):
        rows = self._integration_query("SELECT * FROM orchestration_subscriptions WHERE tenant_id=%s", (tenant_id,))
        return {**rows[0], "enabled": bool(rows[0]["enabled"])} if rows else None

    def subscribe(self, tenant_id, enabled):
        now = utcnow()
        self._integration_query("INSERT INTO orchestration_subscriptions(tenant_id,enabled,enrolled_at,updated_at) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT(tenant_id) DO UPDATE SET enabled=excluded.enabled,"
            "enrolled_at=CASE WHEN orchestration_subscriptions.enabled=false AND excluded.enabled=true "
            "THEN excluded.enrolled_at ELSE orchestration_subscriptions.enrolled_at END,updated_at=excluded.updated_at",
            (tenant_id, enabled, now, now), write=True)
        return self.subscription(tenant_id)

    def registered_regulation(self, workflow_id):
        rows = self._integration_query("SELECT * FROM orchestration_regulatory_inputs WHERE workflow_id=%s", (workflow_id,))
        return {**rows[0], "regulation": json.loads(rows[0]["payload_json"])} if rows else None

    def register_regulation(self, workflow_id, regulation, operator):
        payload = json.dumps(regulation, sort_keys=True)
        self._integration_query("INSERT INTO orchestration_regulatory_inputs(workflow_id,payload_json,registered_by,created_at) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT(workflow_id) DO NOTHING",
            (workflow_id, payload, operator, utcnow()), write=True)
        saved = self.registered_regulation(workflow_id)
        if saved["payload_json"] != payload:
            raise ValueError("Regulatory input is already registered and immutable for this publication")
        return saved

    def subscriber_active(self, tenant_id):
        if hasattr(self, "pool"):
            rows = self._rows("SELECT s.enabled FROM orchestration_subscriptions s JOIN tenant_organizations t "
                "ON t.id=s.tenant_id WHERE s.tenant_id=%s AND t.is_active=true", (tenant_id,))
            return bool(rows and rows[0]["enabled"])
        return bool((self.subscription(tenant_id) or {}).get("enabled"))

    def enqueue_subscribers(self, event, workflow_id):
        if hasattr(self, "pool"):
            with self.pool.connection() as conn, conn.transaction():
                enqueue_postgres_subscribers(conn, event, workflow_id)
            return
        # SQLite is deliberately a single-instance development backend.
        for row in self._integration_query("SELECT * FROM orchestration_subscriptions WHERE enabled=true AND enrolled_at<=%s",
                                           (event["verified_at"],)):
            payload = reference_payload(event, workflow_id, row["tenant_id"])
            self.conn.execute("INSERT INTO dispatch_outbox(event_id,tenant_id,payload_json,status,attempts,created_at,updated_at) "
                "VALUES (?,?,?,'PENDING',0,?,?) ON CONFLICT(event_id,tenant_id) DO NOTHING",
                (event["event_id"], row["tenant_id"], json.dumps(payload, sort_keys=True), utcnow(), utcnow()))
        self.conn.commit()

    def freeze_dispatch(self, outbox_id, payload, *, explicit_request=False):
        table = "orchestration_dispatch_outbox" if hasattr(self, "pool") else "dispatch_outbox"
        # First resolver wins, even if another worker loaded the same request.
        condition = ("payload_json::jsonb ->> 'resolve_registered'='true'" if hasattr(self, "pool") else
                     "json_extract(payload_json, '$.resolve_registered')=1")
        statuses = "('PENDING','RETRY','CANCELLED')" if explicit_request else "('PENDING','RETRY')"
        self._integration_query(f"UPDATE {table} SET payload_json=%s,updated_at=%s,"
                                "status=CASE WHEN status='CANCELLED' THEN 'PENDING' ELSE status END WHERE id=%s "
                                f"AND status IN {statuses} AND {condition}",
                                (json.dumps(payload, sort_keys=True), utcnow(), outbox_id), write=True)

    def cancel_dispatch(self, outbox_id):
        table = "orchestration_dispatch_outbox" if hasattr(self, "pool") else "dispatch_outbox"
        self._integration_query(f"UPDATE {table} SET status='CANCELLED',last_error='SUBSCRIPTION_INACTIVE',updated_at=%s "
                                "WHERE id=%s AND status IN ('PENDING','RETRY')", (utcnow(), outbox_id), write=True)


def reference_payload(event, workflow_id, tenant_id):
    # This is an explicit unresolved reference, NOT a fabricated NBFC profile.
    return {"event": event, "profile": {"id": tenant_id}, "resolve_registered": True,
            "source_workflow_id": workflow_id}


def enqueue_postgres_subscribers(conn, event, workflow_id):
    rows = conn.execute("SELECT s.tenant_id FROM orchestration_subscriptions s JOIN tenant_organizations t "
        "ON t.id=s.tenant_id WHERE s.enabled=true AND t.is_active=true AND s.enrolled_at<=%s",
        (event["verified_at"],)).fetchall()
    for row in rows:
        now = utcnow()
        conn.execute("INSERT INTO orchestration_dispatch_outbox(event_id,tenant_id,payload_json,status,attempts,created_at,updated_at) "
            "VALUES (%s,%s,%s,'PENDING',0,%s,%s) ON CONFLICT(event_id,tenant_id) DO NOTHING",
            (event["event_id"], row["tenant_id"],
             json.dumps(reference_payload(event, workflow_id, row["tenant_id"]), sort_keys=True), now, now))
