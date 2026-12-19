"""Add persistent regulation, compliance, and export bundle tables.

Revision ID: 0008_persistent_regulation_and_exports
Revises: 0007_obligation_graph_and_fabric
Create Date: 2026-12-19 17:10:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0008_persistent_regulation_and_exports"
down_revision: Union[str, Sequence[str], None] = "0007_obligation_graph_and_fabric"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _existing_tables()
    json_col = _json_type()

    if "reg_regulations" not in existing:
        op.create_table(
            "reg_regulations",
            sa.Column("tenant_id", sa.String(100), primary_key=True),
            sa.Column("regulation_id", sa.String(120), primary_key=True),
            sa.Column("payload_json", json_col, nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "reg_clauses" not in existing:
        op.create_table(
            "reg_clauses",
            sa.Column("tenant_id", sa.String(100), primary_key=True),
            sa.Column("regulation_id", sa.String(120), primary_key=True),
            sa.Column("clause_id", sa.String(160), primary_key=True),
            sa.Column("payload_json", json_col, nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_reg_clauses_regulation_id", "reg_clauses", ["regulation_id"])

    if "reg_obligations" not in existing:
        op.create_table(
            "reg_obligations",
            sa.Column("tenant_id", sa.String(100), primary_key=True),
            sa.Column("regulation_id", sa.String(120), primary_key=True),
            sa.Column("obligation_id", sa.String(160), primary_key=True),
            sa.Column("payload_json", json_col, nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_reg_obligations_regulation_id", "reg_obligations", ["regulation_id"])

    if "reg_ingestion_jobs" not in existing:
        op.create_table(
            "reg_ingestion_jobs",
            sa.Column("job_id", sa.String(120), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("idempotency_key", sa.String(200), nullable=True),
            sa.Column("payload_json", json_col, nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_reg_job_tenant_idem"),
        )
        op.create_index("ix_reg_ingestion_jobs_tenant_id", "reg_ingestion_jobs", ["tenant_id"])

    if "reg_audit_events" not in existing:
        op.create_table(
            "reg_audit_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("event_id", sa.String(120), nullable=True),
            sa.Column("payload_json", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_reg_audit_events_tenant_id", "reg_audit_events", ["tenant_id"])
        op.create_index("ix_reg_audit_events_event_id", "reg_audit_events", ["event_id"])

    if "reg_tenant_profiles" not in existing:
        op.create_table(
            "reg_tenant_profiles",
            sa.Column("tenant_id", sa.String(100), primary_key=True),
            sa.Column("profile_json", json_col, nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "reg_assessments" not in existing:
        op.create_table(
            "reg_assessments",
            sa.Column("tenant_id", sa.String(100), primary_key=True),
            sa.Column("check_id", sa.String(120), primary_key=True),
            sa.Column("result_json", json_col, nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "export_bundles" not in existing:
        op.create_table(
            "export_bundles",
            sa.Column("export_id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("export_type", sa.String(50), nullable=False, server_default="regulator_pack"),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("object_key", sa.String(500), nullable=False),
            sa.Column("bundle_sha256", sa.String(64), nullable=False),
            sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("pii_redacted", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("requested_by", sa.String(200), nullable=True),
            sa.Column("manifest_json", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_export_bundles_tenant_id", "export_bundles", ["tenant_id"])
        op.create_index("ix_export_bundles_bundle_sha256", "export_bundles", ["bundle_sha256"])


def downgrade() -> None:
    existing = _existing_tables()
    for table in [
        "export_bundles",
        "reg_assessments",
        "reg_tenant_profiles",
        "reg_audit_events",
        "reg_ingestion_jobs",
        "reg_obligations",
        "reg_clauses",
        "reg_regulations",
    ]:
        if table in existing:
            op.drop_table(table)
