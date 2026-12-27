"""Persist Alert Delivery & DLQ records with PostgreSQL RLS (F-08).

Revision ID: 0015_alert_dlq_persistence
Revises: 0014_extended_rls_policies
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0015_alert_dlq_persistence"
down_revision = "0014_extended_rls_policies"
branch_labels = None
depends_on = None


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "alert_delivery_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.String(128), nullable=False, index=True),
        sa.Column("alert_id", sa.String(128), nullable=False, index=True),
        sa.Column("channel", sa.String(64), nullable=False),
        sa.Column("payload_json", _json_type(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("status", sa.String(32), nullable=False, server_default="PENDING", index=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("escalated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("history_json", _json_type(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "alert_id", name="uq_alert_delivery_tenant_alert"),
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE alert_delivery_records ENABLE ROW LEVEL SECURITY;")
        op.execute("DROP POLICY IF EXISTS tenant_isolation_alert_delivery_records ON alert_delivery_records;")
        op.execute(
            "CREATE POLICY tenant_isolation_alert_delivery_records ON alert_delivery_records "
            "USING (tenant_id = current_setting('app.tenant_id', true));"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS tenant_isolation_alert_delivery_records ON alert_delivery_records;")
        op.execute("ALTER TABLE alert_delivery_records DISABLE ROW LEVEL SECURITY;")
    op.drop_table("alert_delivery_records")
