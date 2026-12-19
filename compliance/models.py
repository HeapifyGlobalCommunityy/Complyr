from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AssessmentStatus(str, Enum):
    compliant = "COMPLIANT"
    at_risk = "AT_RISK"
    non_compliant = "NON_COMPLIANT"
    insufficient_evidence = "INSUFFICIENT_EVIDENCE"
    pending_review = "PENDING_REVIEW"


class EvidenceStatus(str, Enum):
    present = "PRESENT"
    missing = "MISSING"
    partial = "PARTIAL"
    not_applicable = "NOT_APPLICABLE"
    unknown = "UNKNOWN"


class ComplianceCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    product: str = Field(min_length=1, max_length=120)
    journey: str = Field(min_length=1, max_length=120)
    vendor: str | None = Field(default=None, max_length=200)
    data_elements: list[str] = Field(default_factory=list, max_length=100)
    customer_type: str = Field(min_length=1, max_length=100)
    nbfc_layer: str = Field(min_length=1, max_length=100)
    evidence: dict[str, Any] = Field(default_factory=dict)


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str
    regulation_id: str
    clause_id: str
    source_span: dict[str, int]


class FailedCheck(BaseModel):
    code: str
    message: str
    citation: Citation | None = None


class AssessmentAssumptions(BaseModel):
    items: list[str] = Field(default_factory=list)


class ImpactedObligation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    clause: str
    issue: str
    required_action: str
    deadline: date | None = None
    citations: list[str]
    obligation_id: str


class VerificationResponse(BaseModel):
    verdict: str
    action: str
    confidence: float = Field(ge=0, le=1)
    citation_coverage: float = Field(ge=0, le=1)
    claims: list[dict[str, Any]] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)
    failed_checks: list[str] = Field(default_factory=list)
    human_review_required: bool
    created_at: datetime
    sha256: str


class ComplianceCheckResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    check_id: str
    status: AssessmentStatus
    confidence: float = Field(ge=0, le=1)
    impacted_obligations: list[ImpactedObligation] = Field(default_factory=list)
    recommended_controls: list[str] = Field(default_factory=list)
    evidence_status: EvidenceStatus
    human_review_required: bool
    verification: VerificationResponse
    regulatory_text: list[dict[str, Any]] = Field(default_factory=list)
    market_practice: list[dict[str, Any]] = Field(default_factory=list)
    ai_recommendations: list[str] = Field(default_factory=list)
    assumptions: AssessmentAssumptions = Field(default_factory=AssessmentAssumptions)
    failed_checks: list[str] = Field(default_factory=list)
    product: str
    journey: str
    vendor: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    latency_ms: int = 0
    time_to_first_impact_ms: int | None = None
    request_sha256: str
    sha256: str = ""


class ComplianceJobAccepted(BaseModel):
    job_id: str
    status: str = "queued"
