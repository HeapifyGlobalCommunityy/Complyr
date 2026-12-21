"""Persist asynchronous compliance requests and worker leases.

Revision ID: 0009_durable_background_jobs
Revises: 0008_persistent_regulation_and_exports
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009_durable_background_jobs"
down_revision = "0008_persistent_regulation_and_exports"
branch_labels = None
depends_on = None


def upgrade():
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "reg_background_jobs",
        sa.Column("job_id", sa.String(120), primary_key=True),
        sa.Column("tenant_id", sa.String(100), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("request_json", json_type, nullable=False),
        sa.Column("payload_json", json_type, nullable=False),
        sa.Column("lease_token", sa.String(32), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_reg_background_jobs_tenant_id", "reg_background_jobs", ["tenant_id"])
    op.create_index("ix_reg_background_jobs_status", "reg_background_jobs", ["status"])


def downgrade():
    op.drop_table("reg_background_jobs")
