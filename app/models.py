from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.authorization import DEFAULT_READ_SCOPES
from app.db import Base


def now_utc():
    return datetime.now(timezone.utc)


class TenantOrganization(Base):
    """Customer organization boundary. For this MVP each tenant represents one NBFC."""
    __tablename__ = "tenant_organizations"
    __table_args__ = (
        UniqueConstraint(
            "applicability_company_id",
            name="uq_tenant_organizations_applicability_company_id",
        ),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    registration_number: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    applicability_company_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class APIKey(Base):
    """Tenant-bound API credential. Only the one-way digest of the secret is stored."""
    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenant_organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    permission: Mapped[str] = mapped_column(String(30), default="read_only")
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=lambda: list(DEFAULT_READ_SCOPES))


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_url: Mapped[str] = mapped_column(String(2000), unique=True, index=True)
    source_page_url: Mapped[str] = mapped_column(String(2000))
    source_name: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(1000))
    document_type: Mapped[str] = mapped_column(String(100), default="rbi_document")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    versions: Mapped[list["DocumentVersion"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "sha256", name="uq_document_hash"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    object_key: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[str] = mapped_column(String(200), default="application/pdf")
    publication_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    extraction_method: Mapped[str] = mapped_column(String(100), default="pymupdf")
    normalized_text: Mapped[str] = mapped_column(Text, default="")
    page_quality: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    document: Mapped[Document] = relationship(back_populates="versions")
    chunks: Mapped[list["TextChunk"]] = relationship(back_populates="version", cascade="all, delete-orphan")


class TextChunk(Base):
    __tablename__ = "text_chunks"
    __table_args__ = (Index("ix_text_chunks_search", "search_vector", postgresql_using="gin"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    section_heading: Mapped[str | None] = mapped_column(String(500), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    search_vector = mapped_column(TSVECTOR)
    version: Mapped[DocumentVersion] = relationship(back_populates="chunks")


class IngestionFailure(Base):
    __tablename__ = "ingestion_failures"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_url: Mapped[str] = mapped_column(String(2000), index=True)
    source_name: Mapped[str] = mapped_column(String(100))
    error: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TenantEntity(Base):
    """Tenant-scoped entities (vendors, products, journeys, policies) for Verifier scope checks."""
    __tablename__ = "tenant_entities"
    __table_args__ = (UniqueConstraint("tenant_id", "entity_type", "entity_id", name="uq_tenant_entity"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    entity_type: Mapped[str] = mapped_column(String(100), index=True)
    entity_id: Mapped[str] = mapped_column(String(200), index=True)
    name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class VerificationRecord(Base):
    """Persisted VerifierAgent results for auditability and retrieval."""
    __tablename__ = "verification_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    output_type: Mapped[str] = mapped_column(String(50))
    verdict: Mapped[str] = mapped_column(String(50), index=True)
    action: Mapped[str] = mapped_column(String(50))
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    citation_coverage: Mapped[float] = mapped_column(Float, default=0.0)
    human_review_required: Mapped[bool] = mapped_column(Boolean, default=False)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_json: Mapped[dict] = mapped_column(JSONB)
    result_json: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class RemediationPlanRecord(Base):
    """PostgreSQL persistence for Team 3 Remediation Plans (replaces in-memory PLANS_DB)."""
    __tablename__ = "remediation_plans"

    remediation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    impact_id: Mapped[str] = mapped_column(String(100), index=True)
    tenant_id: Mapped[str] = mapped_column(String(100), default="default", index=True)
    review_status: Mapped[str] = mapped_column(String(50), index=True)
    human_review_required: Mapped[bool] = mapped_column(Boolean, default=True)
    audit_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    plan_json: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)
    decisions: Mapped[list["RemediationDecisionRecord"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan"
    )


class RemediationDecisionRecord(Base):
    """Immutable log of human review decisions for Remediation Plans."""
    __tablename__ = "remediation_decisions"

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    remediation_id: Mapped[str] = mapped_column(
        ForeignKey("remediation_plans.remediation_id", ondelete="CASCADE"), index=True
    )
    reviewer_name: Mapped[str] = mapped_column(String(200))
    reviewer_role: Mapped[str] = mapped_column(String(100))
    decision: Mapped[str] = mapped_column(String(50))
    comments: Mapped[str] = mapped_column(Text)
    signature_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    plan: Mapped[RemediationPlanRecord] = relationship(back_populates="decisions")


class PipelineRunRecord(Base):
    """Tracks end-to-end automated pipeline runs triggered by regulatory ingestion."""
    __tablename__ = "pipeline_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    base_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True
    )
    tenant_id: Mapped[str] = mapped_column(String(100), default="default", index=True)
    status: Mapped[str] = mapped_column(String(50), default="PENDING", index=True)
    diff_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applicability_summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    verification_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    remediation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
