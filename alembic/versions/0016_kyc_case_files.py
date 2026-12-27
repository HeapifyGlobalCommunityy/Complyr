"""Persist KYC case files with PostgreSQL RLS (F-08).

Revision ID: 0016_kyc_case_files
Revises: 0015_alert_dlq_persistence
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016_kyc_case_files"
down_revision = "0015_alert_dlq_persistence"
branch_labels = None
depends_on = None


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "kyc_case_files",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.String(128), nullable=False, index=True),
        sa.Column("case_id", sa.String(128), nullable=False, index=True),
        sa.Column("customer_ref", sa.String(128), nullable=False, index=True),
        sa.Column("payload_json", _json_type(), nullable=False),
        sa.Column("sha256_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "case_id", name="uq_kyc_case_tenant_case"),
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE kyc_case_files ENABLE ROW LEVEL SECURITY;")
        op.execute("DROP POLICY IF EXISTS tenant_isolation_kyc_case_files ON kyc_case_files;")
        op.execute(
            "CREATE POLICY tenant_isolation_kyc_case_files ON kyc_case_files "
            "USING (tenant_id = current_setting('app.tenant_id', true));"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS tenant_isolation_kyc_case_files ON kyc_case_files;")
        op.execute("ALTER TABLE kyc_case_files DISABLE ROW LEVEL SECURITY;")
    op.drop_table("kyc_case_files")
