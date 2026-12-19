"""Pydantic v2 schemas for the Canonical Obligation Graph & Compliance Fabric."""
from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class NodeType(str, Enum):
    OBLIGATION = "OBLIGATION"
    APPLIES_TO = "APPLIES_TO"
    CONTROL = "CONTROL"
    EVIDENCE = "EVIDENCE"
    OWNER = "OWNER"
    SYSTEM = "SYSTEM"
    RISK = "RISK"
    DEADLINE = "DEADLINE"


class EdgeType(str, Enum):
    APPLIES_TO = "APPLIES_TO"
    ENFORCED_BY = "ENFORCED_BY"
    EVIDENCED_BY = "EVIDENCED_BY"
    OWNED_BY = "OWNED_BY"
    IMPLEMENTED_IN = "IMPLEMENTED_IN"
    CARRIES_RISK = "CARRIES_RISK"
    DUE_BY = "DUE_BY"
    MAPS_TO = "MAPS_TO"
    DEPENDS_ON = "DEPENDS_ON"


class RiskSeverity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class VendorType(str, Enum):
    LSP = "LSP"
    DLA = "DLA"
    CLOUD = "CLOUD"
    KYC = "KYC"
    COLLECTIONS = "COLLECTIONS"
    OTHER = "OTHER"


class TicketStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    BLOCKED = "BLOCKED"
    DONE = "DONE"
    CANCELLED = "CANCELLED"


class ApprovalDecision(str, Enum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"


# Canonical chain order for completeness checks
OBLIGATION_CHAIN_NODE_TYPES: tuple[NodeType, ...] = (
    NodeType.OBLIGATION,
    NodeType.APPLIES_TO,
    NodeType.CONTROL,
    NodeType.EVIDENCE,
    NodeType.OWNER,
    NodeType.SYSTEM,
    NodeType.RISK,
    NodeType.DEADLINE,
)


# ------------------------------------------------------------------------------
# Graph Schemas
# ------------------------------------------------------------------------------


class NodeCreate(BaseModel):
    node_type: NodeType
    title: str = Field(..., min_length=1, max_length=500)
    description: str = ""
    external_ref: str | None = Field(default=None, max_length=200)
    source_document_id: int | None = None
    source_version_id: int | None = None
    source_page: int | None = Field(default=None, ge=1)
    source_char_start: int | None = Field(default=None, ge=0)
    source_char_end: int | None = Field(default=None, ge=0)
    status: str = "ACTIVE"
    risk_severity: RiskSeverity | None = None
    deadline_date: date | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    requires_human_review: bool = False
    attributes: dict[str, Any] = Field(default_factory=dict)


class NodeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    node_type: NodeType
    external_ref: str | None
    title: str
    description: str
    source_document_id: int | None
    source_version_id: int | None
    source_page: int | None
    source_char_start: int | None
    source_char_end: int | None
    status: str
    risk_severity: str | None
    deadline_date: date | None
    confidence: float
    requires_human_review: bool
    attributes: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class EdgeCreate(BaseModel):
    from_node_id: str = Field(..., min_length=1, max_length=80)
    to_node_id: str = Field(..., min_length=1, max_length=80)
    edge_type: EdgeType
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    rationale: str = ""
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class EdgeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    from_node_id: str
    to_node_id: str
    edge_type: EdgeType
    confidence: float
    rationale: str
    metadata_json: dict[str, Any]
    created_at: datetime


class ObligationChainResponse(BaseModel):
    """Full 8-hop obligation chain with explicit gap reporting."""
    obligation: NodeResponse
    applies_to: list[NodeResponse] = Field(default_factory=list)
    controls: list[NodeResponse] = Field(default_factory=list)
    evidence: list[NodeResponse] = Field(default_factory=list)
    owners: list[NodeResponse] = Field(default_factory=list)
    systems: list[NodeResponse] = Field(default_factory=list)
    risks: list[NodeResponse] = Field(default_factory=list)
    deadlines: list[NodeResponse] = Field(default_factory=list)
    edges: list[EdgeResponse] = Field(default_factory=list)
    missing_links: list[str] = Field(default_factory=list)
    chain_complete: bool = False


# ------------------------------------------------------------------------------
# Compliance Fabric Schemas
# ------------------------------------------------------------------------------


class PolicyCreate(BaseModel):
    policy_key: str = Field(..., min_length=1, max_length=120)
    title: str = Field(..., min_length=1, max_length=400)
    version: str = Field(default="1.0", max_length=40)
    owner_role: str | None = None
    status: str = "ACTIVE"
    document_ref: str | None = None
    effective_date: date | None = None
    sha256: str | None = Field(default=None, max_length=64)
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class PolicyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    policy_id: str
    tenant_id: str
    policy_key: str
    title: str
    version: str
    owner_role: str | None
    status: str
    document_ref: str | None
    effective_date: date | None
    sha256: str | None
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class JourneyCreate(BaseModel):
    product: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=200)
    stage: str = "onboarding"
    owner_role: str | None = None
    status: str = "ACTIVE"
    compliance_score: float | None = Field(default=None, ge=0.0, le=100.0)
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class JourneyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    journey_id: str
    tenant_id: str
    product: str
    name: str
    stage: str
    owner_role: str | None
    status: str
    compliance_score: float | None
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class VendorCreate(BaseModel):
    vendor_key: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=300)
    vendor_type: VendorType = VendorType.LSP
    risk_tier: RiskSeverity = RiskSeverity.MEDIUM
    data_localization_status: str = "UNKNOWN"
    attestation_status: str = "PENDING"
    status: str = "ACTIVE"
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class VendorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    vendor_id: str
    tenant_id: str
    vendor_key: str
    name: str
    vendor_type: str
    risk_tier: str
    data_localization_status: str
    attestation_status: str
    status: str
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ConsentLogCreate(BaseModel):
    journey_id: str | None = None
    subject_ref: str = Field(..., min_length=1, max_length=120, description="Tokenized non-PII subject identifier")
    purpose: str = Field(..., min_length=1, max_length=300)
    granted: bool = True
    channel: str = "mobile_app"
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class ConsentLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    consent_id: str
    tenant_id: str
    journey_id: str | None
    subject_ref: str
    purpose: str
    granted: bool
    channel: str
    artifact_sha256: str
    captured_at: datetime
    metadata_json: dict[str, Any]


class DataFlowCreate(BaseModel):
    source_system: str = Field(..., min_length=1, max_length=200)
    destination_system: str = Field(..., min_length=1, max_length=200)
    vendor_id: str | None = None
    data_elements: list[str] = Field(default_factory=list)
    residency_region: str = "ap-south-1"
    encrypted: bool = True
    status: str = "ACTIVE"
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class DataFlowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    flow_id: str
    tenant_id: str
    source_system: str
    destination_system: str
    vendor_id: str | None
    data_elements: list[str]
    residency_region: str
    encrypted: bool
    status: str
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class TicketCreate(BaseModel):
    remediation_id: str | None = None
    external_system: str = "INTERNAL"
    external_key: str | None = None
    title: str = Field(..., min_length=1, max_length=400)
    owner_role: str | None = None
    status: TicketStatus = TicketStatus.OPEN
    due_date: date | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class TicketStatusUpdate(BaseModel):
    status: TicketStatus


class TicketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticket_id: str
    tenant_id: str
    remediation_id: str | None
    external_system: str
    external_key: str | None
    title: str
    owner_role: str | None
    status: str
    due_date: date | None
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ApprovalCreate(BaseModel):
    subject_type: str = Field(..., min_length=1, max_length=60)
    subject_id: str = Field(..., min_length=1, max_length=120)
    reviewer_name: str = Field(..., min_length=1, max_length=200)
    reviewer_role: str = Field(..., min_length=1, max_length=100)
    decision: ApprovalDecision
    comments: str = ""


class ApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    approval_id: str
    tenant_id: str
    subject_type: str
    subject_id: str
    reviewer_name: str
    reviewer_role: str
    decision: str
    comments: str
    signature_hash: str
    decided_at: datetime


class FabricSnapshotResponse(BaseModel):
    tenant_id: str
    obligations_count: int
    complete_chains_count: int
    incomplete_chains_count: int
    policies_count: int
    journeys_count: int
    vendors_count: int
    at_risk_vendors_count: int
    consent_logs_count: int
    data_flows_count: int
    non_india_data_flows_count: int
    open_tickets_count: int
    approvals_count: int
