"""SQLAlchemy ORM models for the Canonical Obligation Graph & Compliance Fabric.

Uses ``JSON().with_variant(JSONB(), "postgresql")`` so models work identically
on PostgreSQL (production) and SQLite (fast host-side unit tests).
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


CANONICAL_TENANT_ID = "__canonical__"


# ==============================================================================
# Canonical Obligation Graph
# Chain: Obligation -> Applies To -> Control -> Evidence -> Owner -> System -> Risk -> Deadline
# ==============================================================================


class GraphNode(Base):
    __tablename__ = "graph_nodes"
    __table_args__ = (
        UniqueConstraint("tenant_id", "node_type", "external_ref", name="uq_graph_node_tenant_type_ref"),
        Index("ix_graph_nodes_tenant_type", "tenant_id", "node_type"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    node_type: Mapped[str] = mapped_column(String(40), index=True)
    external_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str] = mapped_column(Text, default="")
    # Grounding references for OBLIGATION nodes (Principle #1: Grounded or silent)
    source_document_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    source_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Operational state
    status: Mapped[str] = mapped_column(String(40), default="ACTIVE", index=True)
    risk_severity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    deadline_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    requires_human_review: Mapped[bool] = mapped_column(Boolean, default=False)
    attributes: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class GraphEdge(Base):
    __tablename__ = "graph_edges"
    __table_args__ = (
        UniqueConstraint("tenant_id", "from_node_id", "to_node_id", "edge_type", name="uq_graph_edge_unique"),
        Index("ix_graph_edges_tenant_from", "tenant_id", "from_node_id"),
        Index("ix_graph_edges_tenant_to", "tenant_id", "to_node_id"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    from_node_id: Mapped[str] = mapped_column(ForeignKey("graph_nodes.id", ondelete="CASCADE"), index=True)
    to_node_id: Mapped[str] = mapped_column(ForeignKey("graph_nodes.id", ondelete="CASCADE"), index=True)
    edge_type: Mapped[str] = mapped_column(String(40), index=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    rationale: Mapped[str] = mapped_column(Text, default="")
    metadata_json: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


# ==============================================================================
# Living Compliance Fabric (per-tenant operational state)
# ==============================================================================


class FabricPolicy(Base):
    __tablename__ = "fabric_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "policy_key", "version", name="uq_fabric_policy_version"),
    )

    policy_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    policy_key: Mapped[str] = mapped_column(String(120), index=True)
    title: Mapped[str] = mapped_column(String(400))
    version: Mapped[str] = mapped_column(String(40), default="1.0")
    owner_role: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="ACTIVE", index=True)
    document_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class FabricJourney(Base):
    __tablename__ = "fabric_journeys"
    __table_args__ = (
        UniqueConstraint("tenant_id", "product", "name", name="uq_fabric_journey_product_name"),
    )

    journey_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    product: Mapped[str] = mapped_column(String(120), index=True)
    name: Mapped[str] = mapped_column(String(200))
    stage: Mapped[str] = mapped_column(String(100), default="onboarding")
    owner_role: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="ACTIVE", index=True)
    compliance_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class FabricVendor(Base):
    __tablename__ = "fabric_vendors"
    __table_args__ = (
        UniqueConstraint("tenant_id", "vendor_key", name="uq_fabric_vendor_key"),
    )

    vendor_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    vendor_key: Mapped[str] = mapped_column(String(120), index=True)
    name: Mapped[str] = mapped_column(String(300))
    vendor_type: Mapped[str] = mapped_column(String(60), default="LSP")
    risk_tier: Mapped[str] = mapped_column(String(20), default="MEDIUM")
    data_localization_status: Mapped[str] = mapped_column(String(40), default="UNKNOWN")
    attestation_status: Mapped[str] = mapped_column(String(40), default="PENDING")
    status: Mapped[str] = mapped_column(String(40), default="ACTIVE", index=True)
    metadata_json: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class FabricConsentLog(Base):
    """Append-only borrower consent record (tokenized subject_ref — no raw PII)."""
    __tablename__ = "fabric_consent_logs"

    consent_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    journey_id: Mapped[str | None] = mapped_column(ForeignKey("fabric_journeys.journey_id", ondelete="SET NULL"), nullable=True, index=True)
    subject_ref: Mapped[str] = mapped_column(String(120), index=True)
    purpose: Mapped[str] = mapped_column(String(300))
    granted: Mapped[bool] = mapped_column(Boolean, default=True)
    channel: Mapped[str] = mapped_column(String(80), default="mobile_app")
    artifact_sha256: Mapped[str] = mapped_column(String(64))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    metadata_json: Mapped[dict] = mapped_column(JSONType, default=dict)


class FabricDataFlow(Base):
    __tablename__ = "fabric_data_flows"

    flow_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    source_system: Mapped[str] = mapped_column(String(200))
    destination_system: Mapped[str] = mapped_column(String(200))
    vendor_id: Mapped[str | None] = mapped_column(ForeignKey("fabric_vendors.vendor_id", ondelete="SET NULL"), nullable=True, index=True)
    data_elements: Mapped[list] = mapped_column(JSONType, default=list)
    residency_region: Mapped[str] = mapped_column(String(60), default="ap-south-1")
    encrypted: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(40), default="ACTIVE", index=True)
    metadata_json: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class FabricTicket(Base):
    __tablename__ = "fabric_tickets"

    ticket_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    remediation_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    external_system: Mapped[str] = mapped_column(String(60), default="INTERNAL")
    external_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    title: Mapped[str] = mapped_column(String(400))
    owner_role: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="OPEN", index=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class FabricApproval(Base):
    """Append-only governance approval record linked to any fabric/graph subject."""
    __tablename__ = "fabric_approvals"

    approval_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    subject_type: Mapped[str] = mapped_column(String(60), index=True)
    subject_id: Mapped[str] = mapped_column(String(120), index=True)
    reviewer_name: Mapped[str] = mapped_column(String(200))
    reviewer_role: Mapped[str] = mapped_column(String(100))
    decision: Mapped[str] = mapped_column(String(40))
    comments: Mapped[str] = mapped_column(Text, default="")
    signature_hash: Mapped[str] = mapped_column(String(64))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
