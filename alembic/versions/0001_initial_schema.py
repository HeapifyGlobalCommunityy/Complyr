"""Initial unified schema for ingestion, semantic diff, verifier, remediation, and pipeline.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-02 07:10:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_tables() -> set[str]:
    bind = op.get_bind()
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    existing = _existing_tables()

    if "documents" not in existing:
        op.create_table(
            "documents",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("source_url", sa.String(2000), nullable=False),
            sa.Column("source_page_url", sa.String(2000), nullable=False),
            sa.Column("source_name", sa.String(100), nullable=False),
            sa.Column("title", sa.String(1000), nullable=False),
            sa.Column("document_type", sa.String(100), nullable=False, server_default="rbi_document"),
            sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("source_url", name="uq_documents_source_url"),
        )
        op.create_index("ix_documents_source_url", "documents", ["source_url"], unique=True)

    if "document_versions" not in existing:
        op.create_table(
            "document_versions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("object_key", sa.String(500), nullable=False),
            sa.Column("content_type", sa.String(200), nullable=False, server_default="application/pdf"),
            sa.Column("publication_date", sa.Date(), nullable=True),
            sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("extraction_method", sa.String(100), nullable=False, server_default="pymupdf"),
            sa.Column("normalized_text", sa.Text(), nullable=False, server_default=""),
            sa.Column("page_quality", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.UniqueConstraint("document_id", "sha256", name="uq_document_hash"),
        )
        op.create_index("ix_document_versions_document_id", "document_versions", ["document_id"])
        op.create_index("ix_document_versions_sha256", "document_versions", ["sha256"])

    if "text_chunks" not in existing:
        op.create_table(
            "text_chunks",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("version_id", sa.Integer(), sa.ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("page_number", sa.Integer(), nullable=False),
            sa.Column("section_heading", sa.String(500), nullable=True),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("char_start", sa.Integer(), nullable=False),
            sa.Column("char_end", sa.Integer(), nullable=False),
            sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
        )
        op.create_index("ix_text_chunks_version_id", "text_chunks", ["version_id"])
        op.create_index("ix_text_chunks_search", "text_chunks", ["search_vector"], postgresql_using="gin")

    if "ingestion_failures" not in existing:
        op.create_table(
            "ingestion_failures",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("source_url", sa.String(2000), nullable=False),
            sa.Column("source_name", sa.String(100), nullable=False),
            sa.Column("error", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_ingestion_failures_source_url", "ingestion_failures", ["source_url"])

    if "semantic_diff_jobs" not in existing:
        op.create_table(
            "semantic_diff_jobs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("base_version_id", sa.Integer(), sa.ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("new_version_id", sa.Integer(), sa.ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("status", sa.String(50), nullable=False, server_default="PENDING"),
            sa.Column("total_changes_detected", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("model_used", sa.String(100), nullable=False),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_semantic_diff_jobs_base_version_id", "semantic_diff_jobs", ["base_version_id"])
        op.create_index("ix_semantic_diff_jobs_new_version_id", "semantic_diff_jobs", ["new_version_id"])

    if "semantic_diff_items" not in existing:
        op.create_table(
            "semantic_diff_items",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("job_id", sa.Integer(), sa.ForeignKey("semantic_diff_jobs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("change_category", sa.String(100), nullable=False),
            sa.Column("modality_shift", sa.String(100), nullable=False, server_default="UNKNOWN"),
            sa.Column("clause_reference", sa.Text(), nullable=False),
            sa.Column("title", sa.Text(), nullable=False),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("base_page", sa.Integer(), nullable=True),
            sa.Column("base_char_start", sa.Integer(), nullable=True),
            sa.Column("base_char_end", sa.Integer(), nullable=True),
            sa.Column("base_text_span", sa.Text(), nullable=True),
            sa.Column("new_page", sa.Integer(), nullable=False),
            sa.Column("new_char_start", sa.Integer(), nullable=False),
            sa.Column("new_char_end", sa.Integer(), nullable=False),
            sa.Column("new_text_span", sa.Text(), nullable=False),
            sa.Column("confidence_score", sa.Float(), nullable=False, server_default="1.0"),
            sa.Column("requires_human_review", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_semantic_diff_items_job_id", "semantic_diff_items", ["job_id"])
        op.create_index("ix_semantic_diff_items_change_category", "semantic_diff_items", ["change_category"])

    if "tenant_entities" not in existing:
        op.create_table(
            "tenant_entities",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("entity_type", sa.String(100), nullable=False),
            sa.Column("entity_id", sa.String(200), nullable=False),
            sa.Column("name", sa.String(500), nullable=True),
            sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "entity_type", "entity_id", name="uq_tenant_entity"),
        )
        op.create_index("ix_tenant_entities_tenant_id", "tenant_entities", ["tenant_id"])

    if "verification_records" not in existing:
        op.create_table(
            "verification_records",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("tenant_id", sa.String(100), nullable=False),
            sa.Column("output_type", sa.String(50), nullable=False),
            sa.Column("verdict", sa.String(50), nullable=False),
            sa.Column("action", sa.String(50), nullable=False),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("citation_coverage", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("human_review_required", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("sha256", sa.String(64), nullable=True),
            sa.Column("request_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
            sa.Column("result_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_verification_records_tenant_id", "verification_records", ["tenant_id"])
        op.create_index("ix_verification_records_verdict", "verification_records", ["verdict"])

    if "remediation_plans" not in existing:
        op.create_table(
            "remediation_plans",
            sa.Column("remediation_id", sa.String(64), primary_key=True),
            sa.Column("impact_id", sa.String(100), nullable=False),
            sa.Column("tenant_id", sa.String(100), nullable=False, server_default="default"),
            sa.Column("review_status", sa.String(50), nullable=False),
            sa.Column("human_review_required", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("audit_hash", sa.String(64), nullable=True),
            sa.Column("plan_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_remediation_plans_impact_id", "remediation_plans", ["impact_id"])
        op.create_index("ix_remediation_plans_tenant_id", "remediation_plans", ["tenant_id"])
        op.create_index("ix_remediation_plans_review_status", "remediation_plans", ["review_status"])

    if "remediation_decisions" not in existing:
        op.create_table(
            "remediation_decisions",
            sa.Column("decision_id", sa.String(64), primary_key=True),
            sa.Column(
                "remediation_id",
                sa.String(64),
                sa.ForeignKey("remediation_plans.remediation_id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("reviewer_name", sa.String(200), nullable=False),
            sa.Column("reviewer_role", sa.String(100), nullable=False),
            sa.Column("decision", sa.String(50), nullable=False),
            sa.Column("comments", sa.Text(), nullable=False),
            sa.Column("signature_hash", sa.String(64), nullable=True),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_remediation_decisions_remediation_id", "remediation_decisions", ["remediation_id"])

    if "pipeline_runs" not in existing:
        op.create_table(
            "pipeline_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_id", sa.Integer(), sa.ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("base_version_id", sa.Integer(), sa.ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("status", sa.String(50), nullable=False, server_default="PENDING"),
            sa.Column("diff_job_id", sa.Integer(), nullable=True),
            sa.Column("applicability_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("verification_id", sa.String(64), nullable=True),
            sa.Column("remediation_id", sa.String(64), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_pipeline_runs_document_id", "pipeline_runs", ["document_id"])
        op.create_index("ix_pipeline_runs_version_id", "pipeline_runs", ["version_id"])
        op.create_index("ix_pipeline_runs_status", "pipeline_runs", ["status"])


def downgrade() -> None:
    for table in [
        "pipeline_runs",
        "remediation_decisions",
        "remediation_plans",
        "verification_records",
        "tenant_entities",
        "semantic_diff_items",
        "semantic_diff_jobs",
        "ingestion_failures",
        "text_chunks",
        "document_versions",
        "documents",
    ]:
        op.drop_table(table)
