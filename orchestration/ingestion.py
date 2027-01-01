"""Save Graph A's existing durable request in the ingestion transaction.

No new queue/table, model invocation, tenant assumptions, or commit is introduced.
The existing recovery worker can execute requests whose Celery notification is lost.
"""
import json
import os

from sqlalchemy import desc, select, text

from app.models import DocumentVersion
from .contracts import new_regulatory_run, utcnow
from .production_agents import serialize_version


def enqueue_persisted_regulatory(session, version: DocumentVersion) -> str:
    if os.getenv("ORCHESTRATION_BACKEND", "postgres") != "postgres":
        raise ValueError("Automatic regulatory ingestion requires PostgreSQL orchestration; "
                         "disable AUTO_PIPELINE_ENABLED for manual-only ingestion")
    if not version.id or not version.normalized_text.strip():
        raise ValueError("A persisted extracted document version is required")
    previous = session.scalar(select(DocumentVersion).where(
        DocumentVersion.document_id == version.document_id, DocumentVersion.id < version.id,
    ).order_by(desc(DocumentVersion.id)).limit(1))
    document = {**serialize_version(version), "ingestion_mode": "persisted"}
    initial = new_regulatory_run(document, serialize_version(previous) if previous else None)
    now = utcnow()
    # Same table and uniqueness constraint as PostgresWorkflowStore.create_run.
    session.execute(text(
        "INSERT INTO orchestration_runs "
        "(workflow_id,graph,tenant_id,idempotency_key,status,initial_json,created_at,updated_at) "
        "VALUES (:workflow_id,'regulatory','',:key,'RUNNING',:initial,:now,:now) "
        "ON CONFLICT (graph,tenant_id,idempotency_key) DO NOTHING"
    ), {"workflow_id": initial["workflow_id"], "key": initial["idempotency_key"],
        "initial": json.dumps(initial), "now": now})
    return session.scalar(text(
        "SELECT workflow_id FROM orchestration_runs "
        "WHERE graph='regulatory' AND tenant_id='' AND idempotency_key=:key"
    ), {"key": initial["idempotency_key"]})
