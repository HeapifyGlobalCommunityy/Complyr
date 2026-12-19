"""
Complyr Team 3: Data Contracts and Schemas
Defines the inputs from Team 2 (Impact Agent), outputs of Remediation Agent,
and governance models for the Human Review Agent.
"""

from datetime import date, datetime, timezone
from enum import Enum
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, ValidationInfo, field_validator

from app.compliance_rules import NBFCLayer, normalize_layer


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _strip_non_blank(value: str, info: ValidationInfo) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{info.field_name} must not be empty or whitespace-only")
    return cleaned


def _strip_optional(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class RiskSeverity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ReviewStatus(str, Enum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    REJECTED = "REJECTED"
    DISPATCHED = "DISPATCHED"
    CLOSED = "CLOSED"
    BLOCKED_LOW_CONFIDENCE = "BLOCKED_LOW_CONFIDENCE"


class SystemTarget(str, Enum):
    JIRA = "JIRA"
    SERVICENOW = "SERVICENOW"
    LINEAR = "LINEAR"
    INTERNAL_CONTROL_REGISTER = "INTERNAL_CONTROL_REGISTER"
    CONTRACT_MANAGEMENT = "CONTRACT_MANAGEMENT"


class ActionStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"
    VERIFIED = "VERIFIED"
    WAIVED = "WAIVED"


class EvidenceVerificationVerdict(str, Enum):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    NEEDS_HUMAN = "NEEDS_HUMAN"


# ==============================================================================
# UPSTREAM INPUT CONTRACT (From Team 2: Impact Agent + Team 3: Verifier Agent)
# ==============================================================================

class ImpactAssessmentInput(BaseModel):
    """Payload received by Remediation Agent from Team 2 (Impact Agent)

    Already verified by the Verifier Agent for citations and grounding.
    """
    impact_id: str = Field(..., description="Unique ID of the detected impact")
    regulation_source: str = Field(..., description="e.g. RBI NBFC Digital Lending Directions 2025")
    clause_id: str = Field(..., description="e.g. Clause 4.2 / Section 7")
    clause_text: str = Field(..., description="Exact regulatory text excerpt")
    citations: List[str] = Field(..., min_length=1, description="Canonical source citations, e.g. ['rbi:12957#clause-2']; at least one (grounded or silent)")
    nbfc_layer: NBFCLayer = Field(..., description="SBR layer; accepts 'middle_layer' or 'NBFC-ML' style, stored as 'NBFC-ML'")
    impacted_product: str = Field(..., description="e.g. personal_loan_dla")
    impacted_journey: str = Field(..., description="e.g. onboarding, loan_disbursal, collections")
    impacted_vendor: Optional[str] = Field(None, description="LSP or 3rd party vendor name if applicable")
    impacted_components: List[str] = Field(default_factory=list, description="e.g. ['consent_screen', 'lsp_agreement', 'cic_reporting']")
    gap_description: str = Field(..., description="Plain-language description of why the current state is non-compliant")
    risk_severity: RiskSeverity = Field(..., description="Risk tier determining human-in-the-loop requirement")
    compliance_deadline: Optional[date] = Field(None, description="Regulatory enforcement deadline YYYY-MM-DD")
    verification_confidence: float = Field(..., ge=0.0, le=1.0, description="Confidence score from Verifier Agent")

    @field_validator("nbfc_layer", mode="before")
    @classmethod
    def _normalize_layer(cls, value):
        return normalize_layer(value)


# ==============================================================================
# REMEDIATION OUTPUT ARTIFACTS
# ==============================================================================

class PolicyRedline(BaseModel):
    """Draft amendment to an internal policy document or vendor contract."""
    document_target: str = Field(..., description="e.g. LSP Master Agreement, Fair Practices Code, Data Retention Policy")
    target_clause_ref: str = Field(..., description="Clause number or section e.g. Clause 7.2 (Data Security)")
    current_clause_text: Optional[str] = Field(None, description="Existing text before amendment")
    proposed_clause_text: str = Field(..., description="Exact proposed replacement / insertion text")
    rationale: str = Field(..., description="Why this amendment satisfies the regulatory mandate")
    citations: List[str] = Field(default_factory=list, description="Associated RBI citations")


class ControlSpecification(BaseModel):
    """New or updated control to be registered in the NBFC's Risk & Control Register."""
    control_id: str = Field(..., description="Unique control ID, e.g. CTRL-DLD-LSP-04")
    title: str = Field(..., description="Concise control title")
    description: str = Field(..., description="Detailed control procedure")
    control_type: str = Field(..., description="PREVENTIVE, DETECTIVE, or CORRECTIVE")
    frequency: str = Field(..., description="REAL_TIME, DAILY, PER_TRANSACTION, QUARTERLY")
    evidence_required: str = Field(..., description="Artifact required to prove compliance during audit")
    owner_role: str = Field(..., description="e.g. Head of Infosec, VP Engineering, Vendor Manager")


class EngineeringTicket(BaseModel):
    """Ready-to-dispatch engineering or operational ticket (e.g. Jira / ServiceNow)."""
    ticket_id: str = Field(..., description="Local identifier for the ticket")
    target_system: SystemTarget = Field(default=SystemTarget.JIRA)
    project_key: str = Field(..., description="e.g. APP, FIN, RISK")
    title: str = Field(..., description="Ticket summary")
    description: str = Field(..., description="Context, regulatory reference, and requirements")
    acceptance_criteria: List[str] = Field(..., description="Unambiguous bullet points that QA/Engineering must meet")
    priority: RiskSeverity = Field(...)
    assignee_role: str = Field(..., description="e.g. Mobile Lead, Backend Architect, Legal Counsel")
    suggested_deadline: Optional[str] = Field(None)


class ComplianceTestCase(BaseModel):
    """Test case to verify remediation in Staging / Production."""
    test_id: str = Field(..., description="e.g. TEST-REG-DLD-001")
    title: str = Field(..., description="What the test validates")
    test_type: str = Field(..., description="API_PAYLOAD_CHECK, UI_CONSENT_AUDIT, DB_LOCALIZATION_CHECK, VENDOR_AUDIT")
    preconditions: str = Field(..., description="Environment prerequisites")
    steps: List[str] = Field(..., description="Execution steps")
    expected_result: str = Field(..., description="What success looks like")


class VendorQuestionnaireItem(BaseModel):
    """Due-diligence inquiry or attestation request for external LSPs/vendors."""
    vendor_target: str = Field(..., description="Target vendor name or type")
    requirement_topic: str = Field(..., description="e.g. Data Localization, ISO 27001 Certification")
    question_text: str = Field(..., description="Formal question for vendor compliance team")
    acceptable_evidence: str = Field(..., description="e.g. SOC2 Type II report, AWS Mumbai architecture diagram")


class ReviewDecision(BaseModel):
    """Task T29: Log of every human review decision (who, when, what) with timestamp and hash."""
    decision_id: str = Field(..., description="Globally unique decision ID")
    remediation_id: str = Field(..., description="Associated remediation plan ID")
    revision: int = Field(default=1, ge=1, description="Plan revision this decision applies to")
    reviewer_name: str = Field(..., description="Name of the executive (Who)")
    reviewer_role: str = Field(..., description="Role: CRO, CISO, GC, etc.")
    decision: ReviewStatus = Field(..., description="Decision: APPROVED, CHANGES_REQUESTED, REJECTED (What)")
    comments: str = Field(..., description="Reviewer rationale and feedback")
    timestamp: datetime = Field(default_factory=_utcnow, description="Exact UTC timestamp (When)")
    signature_hash: Optional[str] = Field(None, description="SHA-256 digital signature of this specific decision")


# ==============================================================================
# MASTER REMEDIATION PLAN & HUMAN REVIEW
# ==============================================================================

class RemediationPlan(BaseModel):
    """The master deliverable produced by the Remediation Agent."""
    remediation_id: str = Field(..., description="Unique remediation plan identifier")
    impact_id: str = Field(..., description="Linked impact assessment ID")
    revision: int = Field(default=1, ge=1, description="Plan revision number, incremented on CHANGES_REQUESTED")
    created_at: datetime = Field(default_factory=_utcnow)
    summary: str = Field(..., description="Executive summary of remediation scope")
    policy_redlines: List[PolicyRedline] = Field(default_factory=list)
    control_specifications: List[ControlSpecification] = Field(default_factory=list)
    tickets: List[EngineeringTicket] = Field(default_factory=list)
    test_cases: List[ComplianceTestCase] = Field(default_factory=list)
    vendor_items: List[VendorQuestionnaireItem] = Field(default_factory=list)
    
    # Governance & Human-in-the-Loop (Tasks T26, T28, T29)
    human_review_required: bool = Field(True, description="Enforced for HIGH/CRITICAL or low confidence")
    review_status: ReviewStatus = Field(default=ReviewStatus.DRAFT)
    assigned_reviewers: List[str] = Field(default_factory=list, description="Roles that must sign off (e.g. CRO, CISO, GC)")
    review_decisions: List[ReviewDecision] = Field(default_factory=list, description="Task T29: Complete audit log of who, when, what")
    audit_hash: Optional[str] = Field(None, description="SHA-256 hash of entire plan for Evidence Vault")
    closure_verified: bool = Field(default=False, description="True only after verified remediation closure")
    closed_at: Optional[datetime] = Field(None, description="UTC timestamp when verified closure completed")
    closure_pack_id: Optional[str] = Field(None, description="Final AuditEvidencePack ID created at closure")
    closure_evidence_pack_ref: Optional[str] = Field(None, description="Final AuditEvidencePack reference URI")


# ==============================================================================
# PHASE 3: REMEDIATION ACTIONS & RESOLUTION EVIDENCE
# ==============================================================================

class RemediationAction(BaseModel):
    """Trackable remediation action item generated from an approved plan."""
    action_id: str = Field(..., min_length=1, description="Unique action ID")
    remediation_id: str = Field(..., min_length=1, description="Parent remediation plan ID")
    tenant_id: str = Field(default="default", min_length=1, description="Tenant scope identifier")
    artifact_type: str = Field(..., min_length=1, description="ticket, control, policy_redline, test_case, vendor_item")
    artifact_key: str = Field(..., min_length=1, description="Stable artifact key within the plan")
    title: str = Field(..., min_length=1, description="Actionable summary")
    owner_role: Optional[str] = Field(None, description="Responsible role")
    status: ActionStatus = Field(default=ActionStatus.OPEN)
    external_ref: Optional[str] = Field(None, description="External ticket or system reference")
    due_date: Optional[date] = Field(None, description="Target completion date")
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    @field_validator("action_id", "remediation_id", "tenant_id", "artifact_type", "artifact_key", "title")
    @classmethod
    def _validate_required_strings(cls, value: str, info: ValidationInfo) -> str:
        return _strip_non_blank(value, info)

    @field_validator("owner_role", "external_ref")
    @classmethod
    def _validate_optional_strings(cls, value: Optional[str]) -> Optional[str]:
        return _strip_optional(value)


class ResolutionEvidenceInput(BaseModel):
    """Payload to submit resolution proof for a remediation action."""
    action_id: str = Field(..., min_length=1)
    evidence_type: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    artifact_ref: str = Field(..., min_length=1)
    artifact_sha256: str = Field(..., min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    submitted_by: str = Field(..., min_length=1)
    submitted_at: datetime = Field(default_factory=_utcnow)

    @field_validator("action_id", "evidence_type", "description", "artifact_ref", "submitted_by")
    @classmethod
    def _validate_required_strings(cls, value: str, info: ValidationInfo) -> str:
        return _strip_non_blank(value, info)

    @field_validator("artifact_sha256")
    @classmethod
    def _normalize_sha256(cls, value: str) -> str:
        return value.lower()


class RemediationResolutionEvidence(BaseModel):
    """Persisted resolution evidence linked to an action and optional Audit Vault entry."""
    evidence_id: str = Field(..., min_length=1, description="Unique evidence ID")
    remediation_id: str = Field(..., min_length=1, description="Parent remediation plan ID")
    action_id: str = Field(..., min_length=1, description="Linked remediation action ID")
    tenant_id: str = Field(default="default", min_length=1, description="Tenant scope identifier")
    evidence_type: str = Field(..., min_length=1, description="Category of resolution proof")
    description: str = Field(..., min_length=1, description="Human/system summary of proof")
    artifact_ref: str = Field(..., min_length=1, description="Reference to stored resolution artifact")
    artifact_sha256: str = Field(..., min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    submitted_by: str = Field(..., min_length=1, description="Submitter identity")
    submitted_at: datetime = Field(default_factory=_utcnow)
    verification_verdict: EvidenceVerificationVerdict = Field(default=EvidenceVerificationVerdict.PENDING)
    verification_issues: List[str] = Field(default_factory=list)
    vault_entry_id: Optional[str] = Field(None, description="Linked AuditEvidenceEntry.entry_id")

    @field_validator(
        "evidence_id",
        "remediation_id",
        "action_id",
        "tenant_id",
        "evidence_type",
        "description",
        "artifact_ref",
        "submitted_by",
    )
    @classmethod
    def _validate_required_strings(cls, value: str, info: ValidationInfo) -> str:
        return _strip_non_blank(value, info)

    @field_validator("vault_entry_id")
    @classmethod
    def _validate_optional_vault_entry(cls, value: Optional[str]) -> Optional[str]:
        return _strip_optional(value)

    @field_validator("artifact_sha256")
    @classmethod
    def _normalize_sha256(cls, value: str) -> str:
        return value.lower()


class RemediationClosureResult(BaseModel):
    """Verified closure summary backed by an Audit Evidence Pack."""
    remediation_id: str = Field(..., min_length=1)
    tenant_id: str = Field(..., min_length=1)
    review_status: ReviewStatus
    closure_verified: bool
    implementation_status: str
    verified_action_ids: List[str] = Field(default_factory=list)
    waived_action_ids: List[str] = Field(default_factory=list)
    evidence_ids: List[str] = Field(default_factory=list)
    artifact_refs: List[str] = Field(default_factory=list)
    closure_event_id: str = Field(..., min_length=1)
    pack_id: str = Field(..., min_length=1)
    evidence_pack_ref: str = Field(..., min_length=1)
    manifest_hash: str = Field(..., min_length=64, max_length=64)
    closed_at: datetime = Field(default_factory=_utcnow)
