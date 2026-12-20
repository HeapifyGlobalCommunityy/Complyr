"""Add persistent Audit Evidence Vault tables (entries and packs).

Revision ID: 0005_audit_vault_and_remediation_closure
Revises: 0004_tenant_profile_map
Create Date: 2026-12-12 13:22:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_audit_vault_and_remediation_closure"
down_revision: Union[str, Sequence[str], None] = "0004_tenant_profile_map"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_tables() -> set[str]:
    bind = op.get_bind()
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    # Preserve descriptive revision IDs: Alembic's default VARCHAR(32) is too short.
    if op.get_bind().dialect.name == "postgresql":
        op.alter_column("alembic_version", "version_num",
                        existing_type=sa.String(32), type_=sa.String(128), existing_nullable=False)
    existing = _existing_tables()

    if "audit_evidence_entries" not in existing:
        op.create_table(
            "audit_evidence_entries",
            sa.Column("entry_id", sa.String(64), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("workflow_id", sa.String(100), nullable=False),
            sa.Column("sequence_no", sa.Integer(), nullable=False),
            sa.Column("event_type", sa.String(100), nullable=False),
            sa.Column("subject_type", sa.String(100), nullable=True),
            sa.Column("subject_id", sa.String(200), nullable=True),
            sa.Column("actor_id", sa.String(200), nullable=True),
            sa.Column("actor_role", sa.String(100), nullable=True),
            sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
            sa.Column("payload_sha256", sa.String(64), nullable=False),
            sa.Column("prev_entry_hash", sa.String(64), nullable=False),
            sa.Column("entry_hash", sa.String(64), nullable=False),
            sa.Column("artifact_ref", sa.String(500), nullable=True),
            sa.Column("artifact_sha256", sa.String(64), nullable=True),
            sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "workflow_id", "sequence_no", name="uq_audit_evidence_tenant_wf_seq"),
        )
        op.create_index("ix_audit_evidence_entries_tenant_id", "audit_evidence_entries", ["tenant_id"])
        op.create_index("ix_audit_evidence_entries_workflow_id", "audit_evidence_entries", ["workflow_id"])
        op.create_index("ix_audit_evidence_entries_event_type", "audit_evidence_entries", ["event_type"])
        op.create_index("ix_audit_evidence_entries_subject_id", "audit_evidence_entries", ["subject_id"])
        op.create_index("ix_audit_evidence_entries_entry_hash", "audit_evidence_entries", ["entry_hash"], unique=True)
        op.create_index(
            "ix_audit_evidence_entries_tenant_wf_seq",
            "audit_evidence_entries",
            ["tenant_id", "workflow_id", "sequence_no"],
        )

    if "audit_evidence_packs" not in existing:
        op.create_table(
            "audit_evidence_packs",
            sa.Column("pack_id", sa.String(64), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("workflow_id", sa.String(100), nullable=False),
            sa.Column("evidence_pack_ref", sa.String(500), nullable=False),
            sa.Column("manifest_hash", sa.String(64), nullable=False),
            sa.Column("manifest_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
            sa.Column("artifact_refs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
            sa.Column("event_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("agent_version", sa.String(100), nullable=False, server_default="orchestration.audit/1.0"),
            sa.Column("export_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_audit_evidence_packs_tenant_id", "audit_evidence_packs", ["tenant_id"])
        op.create_index("ix_audit_evidence_packs_workflow_id", "audit_evidence_packs", ["workflow_id"])
        op.create_index("ix_audit_evidence_packs_manifest_hash", "audit_evidence_packs", ["manifest_hash"])
        op.create_index("ix_audit_evidence_packs_tenant_wf", "audit_evidence_packs", ["tenant_id", "workflow_id"])


def downgrade() -> None:
    existing = _existing_tables()
    for table in ["audit_evidence_packs", "audit_evidence_entries"]:
        if table in existing:
            op.drop_table(table)
