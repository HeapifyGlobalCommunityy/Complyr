"""Add remediation_actions and remediation_resolution_evidence tables.

Revision ID: 0006_remediation_actions_and_evidence
Revises: 0005_audit_vault_and_remediation_closure
Create Date: 2026-12-12 15:35:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0006_remediation_actions_and_evidence"
down_revision: Union[str, Sequence[str], None] = "0005_audit_vault_and_remediation_closure"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_tables() -> set[str]:
    bind = op.get_bind()
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    existing = _existing_tables()

    if "remediation_actions" not in existing:
        op.create_table(
            "remediation_actions",
            sa.Column("action_id", sa.String(64), primary_key=True),
            sa.Column(
                "remediation_id",
                sa.String(64),
                sa.ForeignKey("remediation_plans.remediation_id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("tenant_id", sa.String(100), nullable=False, server_default="default"),
            sa.Column("artifact_type", sa.String(50), nullable=False),
            sa.Column("artifact_key", sa.String(200), nullable=False),
            sa.Column("title", sa.String(500), nullable=False),
            sa.Column("owner_role", sa.String(100), nullable=True),
            sa.Column("status", sa.String(50), nullable=False, server_default="OPEN"),
            sa.Column("external_ref", sa.String(200), nullable=True),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "remediation_id",
                "artifact_type",
                "artifact_key",
                name="uq_remediation_action_item",
            ),
        )
        op.create_index("ix_remediation_actions_remediation_id", "remediation_actions", ["remediation_id"])
        op.create_index("ix_remediation_actions_tenant_id", "remediation_actions", ["tenant_id"])
        op.create_index("ix_remediation_actions_artifact_type", "remediation_actions", ["artifact_type"])
        op.create_index("ix_remediation_actions_status", "remediation_actions", ["status"])
        op.create_index("ix_remediation_actions_tenant_rem", "remediation_actions", ["tenant_id", "remediation_id"])
        op.create_index("ix_remediation_actions_tenant_status", "remediation_actions", ["tenant_id", "status"])

    if "remediation_resolution_evidence" not in existing:
        op.create_table(
            "remediation_resolution_evidence",
            sa.Column("evidence_id", sa.String(64), primary_key=True),
            sa.Column(
                "remediation_id",
                sa.String(64),
                sa.ForeignKey("remediation_plans.remediation_id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "action_id",
                sa.String(64),
                sa.ForeignKey("remediation_actions.action_id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("tenant_id", sa.String(100), nullable=False, server_default="default"),
            sa.Column("evidence_type", sa.String(100), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("artifact_ref", sa.String(500), nullable=False),
            sa.Column("artifact_sha256", sa.String(64), nullable=False),
            sa.Column("submitted_by", sa.String(200), nullable=False),
            sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("verification_verdict", sa.String(50), nullable=False, server_default="PENDING"),
            sa.Column(
                "verification_issues",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
            sa.Column(
                "vault_entry_id",
                sa.String(64),
                sa.ForeignKey("audit_evidence_entries.entry_id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        op.create_index(
            "ix_remediation_resolution_evidence_remediation_id",
            "remediation_resolution_evidence",
            ["remediation_id"],
        )
        op.create_index(
            "ix_remediation_resolution_evidence_action_id",
            "remediation_resolution_evidence",
            ["action_id"],
        )
        op.create_index(
            "ix_remediation_resolution_evidence_tenant_id",
            "remediation_resolution_evidence",
            ["tenant_id"],
        )
        op.create_index(
            "ix_remediation_resolution_evidence_evidence_type",
            "remediation_resolution_evidence",
            ["evidence_type"],
        )
        op.create_index(
            "ix_remediation_resolution_evidence_artifact_sha256",
            "remediation_resolution_evidence",
            ["artifact_sha256"],
        )
        op.create_index(
            "ix_remediation_resolution_evidence_verification_verdict",
            "remediation_resolution_evidence",
            ["verification_verdict"],
        )
        op.create_index(
            "ix_remediation_resolution_evidence_vault_entry_id",
            "remediation_resolution_evidence",
            ["vault_entry_id"],
        )
        op.create_index(
            "ix_remediation_evidence_tenant_rem",
            "remediation_resolution_evidence",
            ["tenant_id", "remediation_id"],
        )
        op.create_index(
            "ix_remediation_evidence_tenant_action",
            "remediation_resolution_evidence",
            ["tenant_id", "action_id"],
        )


def downgrade() -> None:
    existing = _existing_tables()
    for table in ["remediation_resolution_evidence", "remediation_actions"]:
        if table in existing:
            op.drop_table(table)
