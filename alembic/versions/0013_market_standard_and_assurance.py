"""Persist Market Standard and Assurance Portal tables with PostgreSQL RLS.

Revision ID: 0013_market_standard_assurance
Revises: 0012_postgres_rls_policies
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013_market_standard_assurance"
down_revision = "0012_postgres_rls_policies"
branch_labels = None
depends_on = None


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "market_standard_submissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cohort", sa.String(64), nullable=False, index=True),
        sa.Column("anon_tenant_hash", sa.String(64), nullable=False, index=True),
        sa.Column("control_coverage_pct", sa.Float(), nullable=False),
        sa.Column("median_remediation_days", sa.Float(), nullable=False),
        sa.Column("verified_evidence_pct", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("cohort", "anon_tenant_hash", name="uq_ms_cohort_tenant"),
    )
    op.create_table(
        "market_standard_opt_outs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("anon_tenant_hash", sa.String(64), nullable=False, index=True),
        sa.Column("segment", sa.String(64), nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("anon_tenant_hash", "segment", name="uq_ms_optout_tenant_seg"),
    )
    op.create_table(
        "assurance_grants",
        sa.Column("grant_id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False, index=True),
        sa.Column("viewer_email", sa.String(254), nullable=False),
        sa.Column("viewer_role", sa.String(64), nullable=False),
        sa.Column("allowed_export_ids", _json_type(), nullable=False),
        sa.Column("read_only", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("purpose", sa.String(300), nullable=False),
        sa.Column("token_preview", sa.String(32), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True, index=True),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "assurance_samples",
        sa.Column("sample_id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False, index=True),
        sa.Column("population_size", sa.Integer(), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("seed", sa.String(64), nullable=False),
        sa.Column("selected_ids", _json_type(), nullable=False),
        sa.Column("sample_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "assurance_exceptions",
        sa.Column("exception_id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False, index=True),
        sa.Column("reference_id", sa.String(128), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("raised_by", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="OPEN"),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in ("assurance_grants", "assurance_samples", "assurance_exceptions"):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
            policy = f"tenant_isolation_{table}"
            op.execute(f"DROP POLICY IF EXISTS {policy} ON {table};")
            op.execute(
                f"CREATE POLICY {policy} ON {table} "
                "USING (tenant_id = current_setting('app.tenant_id', true));"
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in ("assurance_grants", "assurance_samples", "assurance_exceptions"):
            op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table};")
            op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    op.drop_table("assurance_exceptions")
    op.drop_table("assurance_samples")
    op.drop_table("assurance_grants")
    op.drop_table("market_standard_opt_outs")
    op.drop_table("market_standard_submissions")
