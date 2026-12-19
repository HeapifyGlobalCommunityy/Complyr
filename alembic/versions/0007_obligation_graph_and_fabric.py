"""Add Canonical Obligation Graph and Living Compliance Fabric tables.

Revision ID: 0007_obligation_graph_and_fabric
Revises: 0006_remediation_actions_and_evidence
Create Date: 2026-12-19 16:25:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_obligation_graph_and_fabric"
down_revision: Union[str, Sequence[str], None] = "0006_remediation_actions_and_evidence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def _existing_tables() -> set[str]:
    bind = op.get_bind()
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    existing = _existing_tables()
    json_col = _json_type()

    if "graph_nodes" not in existing:
        op.create_table(
            "graph_nodes",
            sa.Column("id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("node_type", sa.String(40), nullable=False),
            sa.Column("external_ref", sa.String(200), nullable=True),
            sa.Column("title", sa.String(500), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("source_document_id", sa.Integer(), nullable=True),
            sa.Column("source_version_id", sa.Integer(), nullable=True),
            sa.Column("source_page", sa.Integer(), nullable=True),
            sa.Column("source_char_start", sa.Integer(), nullable=True),
            sa.Column("source_char_end", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(40), nullable=False, server_default="ACTIVE"),
            sa.Column("risk_severity", sa.String(20), nullable=True),
            sa.Column("deadline_date", sa.Date(), nullable=True),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
            sa.Column("requires_human_review", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("attributes", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "node_type", "external_ref", name="uq_graph_node_tenant_type_ref"),
        )
        op.create_index("ix_graph_nodes_tenant_id", "graph_nodes", ["tenant_id"])
        op.create_index("ix_graph_nodes_node_type", "graph_nodes", ["node_type"])
        op.create_index("ix_graph_nodes_tenant_type", "graph_nodes", ["tenant_id", "node_type"])
        op.create_index("ix_graph_nodes_source_document_id", "graph_nodes", ["source_document_id"])
        op.create_index("ix_graph_nodes_status", "graph_nodes", ["status"])

    if "graph_edges" not in existing:
        op.create_table(
            "graph_edges",
            sa.Column("id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("from_node_id", sa.String(80), sa.ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
            sa.Column("to_node_id", sa.String(80), sa.ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
            sa.Column("edge_type", sa.String(40), nullable=False),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
            sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
            sa.Column("metadata_json", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "from_node_id", "to_node_id", "edge_type", name="uq_graph_edge_unique"),
        )
        op.create_index("ix_graph_edges_tenant_id", "graph_edges", ["tenant_id"])
        op.create_index("ix_graph_edges_from_node_id", "graph_edges", ["from_node_id"])
        op.create_index("ix_graph_edges_to_node_id", "graph_edges", ["to_node_id"])
        op.create_index("ix_graph_edges_edge_type", "graph_edges", ["edge_type"])
        op.create_index("ix_graph_edges_tenant_from", "graph_edges", ["tenant_id", "from_node_id"])
        op.create_index("ix_graph_edges_tenant_to", "graph_edges", ["tenant_id", "to_node_id"])

    if "fabric_policies" not in existing:
        op.create_table(
            "fabric_policies",
            sa.Column("policy_id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("policy_key", sa.String(120), nullable=False),
            sa.Column("title", sa.String(400), nullable=False),
            sa.Column("version", sa.String(40), nullable=False, server_default="1.0"),
            sa.Column("owner_role", sa.String(100), nullable=True),
            sa.Column("status", sa.String(40), nullable=False, server_default="ACTIVE"),
            sa.Column("document_ref", sa.String(500), nullable=True),
            sa.Column("effective_date", sa.Date(), nullable=True),
            sa.Column("sha256", sa.String(64), nullable=True),
            sa.Column("metadata_json", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "policy_key", "version", name="uq_fabric_policy_version"),
        )
        op.create_index("ix_fabric_policies_tenant_id", "fabric_policies", ["tenant_id"])
        op.create_index("ix_fabric_policies_policy_key", "fabric_policies", ["policy_key"])
        op.create_index("ix_fabric_policies_status", "fabric_policies", ["status"])

    if "fabric_journeys" not in existing:
        op.create_table(
            "fabric_journeys",
            sa.Column("journey_id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("product", sa.String(120), nullable=False),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("stage", sa.String(100), nullable=False, server_default="onboarding"),
            sa.Column("owner_role", sa.String(100), nullable=True),
            sa.Column("status", sa.String(40), nullable=False, server_default="ACTIVE"),
            sa.Column("compliance_score", sa.Float(), nullable=True),
            sa.Column("metadata_json", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "product", "name", name="uq_fabric_journey_product_name"),
        )
        op.create_index("ix_fabric_journeys_tenant_id", "fabric_journeys", ["tenant_id"])
        op.create_index("ix_fabric_journeys_product", "fabric_journeys", ["product"])
        op.create_index("ix_fabric_journeys_status", "fabric_journeys", ["status"])

    if "fabric_vendors" not in existing:
        op.create_table(
            "fabric_vendors",
            sa.Column("vendor_id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("vendor_key", sa.String(120), nullable=False),
            sa.Column("name", sa.String(300), nullable=False),
            sa.Column("vendor_type", sa.String(60), nullable=False, server_default="LSP"),
            sa.Column("risk_tier", sa.String(20), nullable=False, server_default="MEDIUM"),
            sa.Column("data_localization_status", sa.String(40), nullable=False, server_default="UNKNOWN"),
            sa.Column("attestation_status", sa.String(40), nullable=False, server_default="PENDING"),
            sa.Column("status", sa.String(40), nullable=False, server_default="ACTIVE"),
            sa.Column("metadata_json", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "vendor_key", name="uq_fabric_vendor_key"),
        )
        op.create_index("ix_fabric_vendors_tenant_id", "fabric_vendors", ["tenant_id"])
        op.create_index("ix_fabric_vendors_vendor_key", "fabric_vendors", ["vendor_key"])
        op.create_index("ix_fabric_vendors_status", "fabric_vendors", ["status"])

    if "fabric_consent_logs" not in existing:
        op.create_table(
            "fabric_consent_logs",
            sa.Column("consent_id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("journey_id", sa.String(80), sa.ForeignKey("fabric_journeys.journey_id", ondelete="SET NULL"), nullable=True),
            sa.Column("subject_ref", sa.String(120), nullable=False),
            sa.Column("purpose", sa.String(300), nullable=False),
            sa.Column("granted", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("channel", sa.String(80), nullable=False, server_default="mobile_app"),
            sa.Column("artifact_sha256", sa.String(64), nullable=False),
            sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("metadata_json", json_col, nullable=False),
        )
        op.create_index("ix_fabric_consent_logs_tenant_id", "fabric_consent_logs", ["tenant_id"])
        op.create_index("ix_fabric_consent_logs_journey_id", "fabric_consent_logs", ["journey_id"])
        op.create_index("ix_fabric_consent_logs_subject_ref", "fabric_consent_logs", ["subject_ref"])

    if "fabric_data_flows" not in existing:
        op.create_table(
            "fabric_data_flows",
            sa.Column("flow_id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("source_system", sa.String(200), nullable=False),
            sa.Column("destination_system", sa.String(200), nullable=False),
            sa.Column("vendor_id", sa.String(80), sa.ForeignKey("fabric_vendors.vendor_id", ondelete="SET NULL"), nullable=True),
            sa.Column("data_elements", json_col, nullable=False),
            sa.Column("residency_region", sa.String(60), nullable=False, server_default="ap-south-1"),
            sa.Column("encrypted", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("status", sa.String(40), nullable=False, server_default="ACTIVE"),
            sa.Column("metadata_json", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_fabric_data_flows_tenant_id", "fabric_data_flows", ["tenant_id"])
        op.create_index("ix_fabric_data_flows_vendor_id", "fabric_data_flows", ["vendor_id"])
        op.create_index("ix_fabric_data_flows_status", "fabric_data_flows", ["status"])

    if "fabric_tickets" not in existing:
        op.create_table(
            "fabric_tickets",
            sa.Column("ticket_id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("remediation_id", sa.String(80), nullable=True),
            sa.Column("external_system", sa.String(60), nullable=False, server_default="INTERNAL"),
            sa.Column("external_key", sa.String(120), nullable=True),
            sa.Column("title", sa.String(400), nullable=False),
            sa.Column("owner_role", sa.String(100), nullable=True),
            sa.Column("status", sa.String(40), nullable=False, server_default="OPEN"),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("metadata_json", json_col, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_fabric_tickets_tenant_id", "fabric_tickets", ["tenant_id"])
        op.create_index("ix_fabric_tickets_remediation_id", "fabric_tickets", ["remediation_id"])
        op.create_index("ix_fabric_tickets_status", "fabric_tickets", ["status"])

    if "fabric_approvals" not in existing:
        op.create_table(
            "fabric_approvals",
            sa.Column("approval_id", sa.String(80), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("subject_type", sa.String(60), nullable=False),
            sa.Column("subject_id", sa.String(120), nullable=False),
            sa.Column("reviewer_name", sa.String(200), nullable=False),
            sa.Column("reviewer_role", sa.String(100), nullable=False),
            sa.Column("decision", sa.String(40), nullable=False),
            sa.Column("comments", sa.Text(), nullable=False, server_default=""),
            sa.Column("signature_hash", sa.String(64), nullable=False),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_fabric_approvals_tenant_id", "fabric_approvals", ["tenant_id"])
        op.create_index("ix_fabric_approvals_subject_type", "fabric_approvals", ["subject_type"])
        op.create_index("ix_fabric_approvals_subject_id", "fabric_approvals", ["subject_id"])


def downgrade() -> None:
    existing = _existing_tables()
    for table in [
        "fabric_approvals",
        "fabric_tickets",
        "fabric_data_flows",
        "fabric_consent_logs",
        "fabric_vendors",
        "fabric_journeys",
        "fabric_policies",
        "graph_edges",
        "graph_nodes",
    ]:
        if table in existing:
            op.drop_table(table)
