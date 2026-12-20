"""PostgreSQL workflow metadata, event history, approvals and dispatch outbox.

Official LangGraph checkpoint tables are versioned by PostgresSaver.setup().
"""
from alembic import op
import sqlalchemy as sa

revision = "0010_postgres_orchestration"
down_revision = "0009_durable_background_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "orchestration_runs",
        sa.Column("workflow_id", sa.Text(), primary_key=True),
        sa.Column("graph", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("result_json", sa.Text()),
        sa.Column("initial_json", sa.Text()),
        sa.Column("checkpoint_thread_id", sa.Text()),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("graph", "tenant_id", "idempotency_key", name="uq_orchestration_run_idem"),
    )
    op.create_index("ix_orchestration_runs_tenant_status", "orchestration_runs", ["tenant_id", "status"])
    op.create_table(
        "orchestration_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("workflow_id", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text()),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("workflow_id", "event_type", "payload_hash", name="uq_orchestration_event"),
    )
    op.create_table(
        "orchestration_approvals",
        sa.Column("workflow_id", sa.Text(), primary_key=True),
        sa.Column("reviewer_id", sa.Text(), primary_key=True),
        sa.Column("decision_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), primary_key=True),
    )
    op.create_table(
        "orchestration_dispatch_outbox",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("assessment_workflow_id", sa.Text()),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("event_id", "tenant_id", name="uq_orchestration_dispatch"),
    )
    op.create_index("ix_orchestration_dispatch_status", "orchestration_dispatch_outbox", ["status"])


def downgrade():
    # Do not delete vendor checkpoint tables: they may hold resumable workflows.
    for table in ("orchestration_dispatch_outbox", "orchestration_approvals", "orchestration_events", "orchestration_runs"):
        op.drop_table(table)
