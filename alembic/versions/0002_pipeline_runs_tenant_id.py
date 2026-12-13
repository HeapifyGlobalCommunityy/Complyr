"""Add tenant_id to pipeline_runs so each run is attributable to one NBFC tenant.

Revision ID: 0002_pipeline_runs_tenant_id
Revises: 0001_initial_schema
Create Date: 2026-12-12 00:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_pipeline_runs_tenant_id"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing rows were all run under the implicit "default" tenant.
    op.add_column(
        "pipeline_runs",
        sa.Column("tenant_id", sa.String(100), nullable=False, server_default="default"),
    )
    op.create_index("ix_pipeline_runs_tenant_id", "pipeline_runs", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_pipeline_runs_tenant_id", table_name="pipeline_runs")
    op.drop_column("pipeline_runs", "tenant_id")
