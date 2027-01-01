"""Core KYC, V-CIP, AML, Sanctions, Drift Detection & Case File logic.

Legal notice: All default review cadences, AML scenario thresholds, and V-CIP
control mappings are configurable defaults. Verify exact statutory values and
reporting timelines against current RBI KYC Master Directions and PMLA Rules
with compliance counsel before production use.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class CustomerRiskTier(str, Enum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"


# Configurable defaults — verify with compliance counsel against current RBI KYC MD.
DEFAULT_REVIEW_PERIOD_YEARS: dict[CustomerRiskTier, int] = {
    CustomerRiskTier.LOW: 10,
    CustomerRiskTier.MODERATE: 8,
    CustomerRiskTier.HIGH: 2,
}

COUNSEL_NOTE = "Verify exact threshold/cadence against current RBI KYC MD & PMLA Rules with compliance counsel."


# ------------------------------------------------------------------------------
# V-CIP Control Assurance
# ------------------------------------------------------------------------------


class VCIPCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    journey_id: str = Field(..., min_length=1, max_length=120)
    secure_infrastructure: bool
    geo_tagging_present: bool
    timestamp_present: bool
    liveness_check_passed: bool
    spoof_detection_enabled: bool
    face_match_passed: bool
    concurrent_audit_enabled: bool
    forged_identity_workflow_enabled: bool


class VCIPAssuranceResult(BaseModel):
    journey_id: str
    status: str  # COMPLIANT | NON_COMPLIANT
    missing_controls: list[str]
    human_review_required: bool
    counsel_note: str = COUNSEL_NOTE


def assess_vcip_controls(req: VCIPCheckRequest) -> VCIPAssuranceResult:
    required = {
        "secure_infrastructure": req.secure_infrastructure,
        "geo_tagging_present": req.geo_tagging_present,
        "timestamp_present": req.timestamp_present,
        "liveness_check_passed": req.liveness_check_passed,
        "spoof_detection_enabled": req.spoof_detection_enabled,
        "face_match_passed": req.face_match_passed,
        "concurrent_audit_enabled": req.concurrent_audit_enabled,
        "forged_identity_workflow_enabled": req.forged_identity_workflow_enabled,
    }
    missing = [name for name, ok in required.items() if not ok]
    return VCIPAssuranceResult(
        journey_id=req.journey_id,
        status="COMPLIANT" if not missing else "NON_COMPLIANT",
        missing_controls=missing,
        human_review_required=bool(missing),
    )


# ------------------------------------------------------------------------------
# Risk-Based Periodic Review Calculator
# ------------------------------------------------------------------------------


class PeriodicReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject_ref: str = Field(..., min_length=1, max_length=120, description="Tokenized non-PII customer ref")
    previous_tier: CustomerRiskTier | None = None
    current_tier: CustomerRiskTier
    last_kyc_date: date
    as_of_date: date | None = None


class PeriodicReviewResult(BaseModel):
    subject_ref: str
    current_tier: CustomerRiskTier
    tier_escalated: bool
    review_interval_years: int
    next_review_due: date
    overdue: bool
    counsel_note: str = COUNSEL_NOTE


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # Feb 29 -> Feb 28
        return d.replace(month=2, day=28, year=d.year + years)


def calculate_periodic_review(req: PeriodicReviewRequest) -> PeriodicReviewResult:
    years = DEFAULT_REVIEW_PERIOD_YEARS[req.current_tier]
    next_due = _add_years(req.last_kyc_date, years)
    as_of = req.as_of_date or datetime.now(timezone.utc).date()
    order = {CustomerRiskTier.LOW: 0, CustomerRiskTier.MODERATE: 1, CustomerRiskTier.HIGH: 2}
    escalated = req.previous_tier is not None and order[req.current_tier] > order[req.previous_tier]
    return PeriodicReviewResult(
        subject_ref=req.subject_ref,
        current_tier=req.current_tier,
        tier_escalated=escalated,
        review_interval_years=years,
        next_review_due=next_due,
        overdue=as_of > next_due,
    )


# ------------------------------------------------------------------------------
# AML Scenario Library (PMLA-aligned configurable catalog)
# ------------------------------------------------------------------------------


class AMLScenario(BaseModel):
    scenario_id: str
    version: str = "1.0"
    name: str
    pattern: str
    escalation_rule: str
    required_evidence: list[str]
    counsel_note: str = COUNSEL_NOTE


AML_SCENARIO_LIBRARY: tuple[AMLScenario, ...] = (
    AMLScenario(
        scenario_id="AML-STRUCT-01",
        name="Structured repayments / split credits",
        pattern="Repeated transactions clustered below reporting thresholds within a short window",
        escalation_rule="Route to AML analyst for STR assessment",
        required_evidence=["transaction_ledger", "source_of_funds_note", "analyst_rationale"],
    ),
    AMLScenario(
        scenario_id="AML-MULE-02",
        name="Rapid pass-through / mule fan-in",
        pattern="High count of unrelated inbound credits followed by immediate outward transfer",
        escalation_rule="Escalate to Principal Officer for PMLA review",
        required_evidence=["counterparty_graph", "device_fingerprint_log", "reviewer_signoff"],
    ),
    AMLScenario(
        scenario_id="AML-DORMANT-03",
        name="Dormant account sudden reactivation",
        pattern="Large transaction volume on previously inactive customer relationship",
        escalation_rule="Trigger enhanced due diligence (EDD) and periodic review reset",
        required_evidence=["updated_kyc_docs", "edd_checklist", "approval_record"],
    ),
    AMLScenario(
        scenario_id="AML-GEO-04",
        name="High-risk jurisdiction exposure",
        pattern="Counterparty or IP/geo-tag linked to FATF-flagged jurisdictions",
        escalation_rule="Block disbursement pending sanctions & Principal Officer clearance",
        required_evidence=["sanctions_screening_report", "geo_tag_log", "po_decision"],
    ),
)


# ------------------------------------------------------------------------------
# Sanctions & Adverse Media Orchestration (OpenSanctions-ready port)
# ------------------------------------------------------------------------------


class SanctionsMatch(BaseModel):
    entity_id: str
    matched_name: str
    dataset: str
    score: float = Field(..., ge=0.0, le=1.0)


class SanctionsProvider(Protocol):
    def screen(self, query_name: str, *, min_score: float = 0.75) -> list[SanctionsMatch]: ...


class SanctionsScreenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject_ref: str = Field(..., min_length=1, max_length=120)
    query_name: str = Field(..., min_length=1, max_length=200)
    min_score: float = Field(default=0.75, ge=0.0, le=1.0)
    false_positive_rationale: str | None = None
    reviewer_id: str | None = None


class SanctionsScreenResult(BaseModel):
    screening_id: str
    subject_ref: str
    verdict: str  # CLEAR | POTENTIAL_MATCH | FALSE_POSITIVE_DOCUMENTED | SCREENING_UNAVAILABLE
    matches: list[SanctionsMatch]
    human_review_required: bool
    evidence_sha256: str
    screening_status: Literal["COMPLETED", "UNAVAILABLE"] = "COMPLETED"
    unavailable_reason: Literal[
        "PROVIDER_NOT_CONFIGURED", "PROVIDER_ERROR", "INVALID_PROVIDER_RESPONSE"
    ] | None = None


def orchestrate_sanctions_screening(
    req: SanctionsScreenRequest,
    provider: SanctionsProvider | None = None,
) -> SanctionsScreenResult:
    matches: list[SanctionsMatch] = []
    unavailable_reason = None
    if provider is None:
        unavailable_reason = "PROVIDER_NOT_CONFIGURED"
    else:
        try:
            response = provider.screen(req.query_name, min_score=req.min_score)
        except Exception:
            # Provider exceptions can contain credentials or customer data. Expose
            # only a stable reason code, never an assumed no-match or raw error.
            unavailable_reason = "PROVIDER_ERROR"
        else:
            if not isinstance(response, list) or any(not isinstance(m, SanctionsMatch) for m in response):
                unavailable_reason = "INVALID_PROVIDER_RESPONSE"
            else:
                matches = response

    screening_status = "UNAVAILABLE" if unavailable_reason else "COMPLETED"
    if unavailable_reason:
        # Caller-supplied reviewer/rationale fields cannot override missing screening.
        verdict = "SCREENING_UNAVAILABLE"
        human_required = True
    elif not matches:
        verdict = "CLEAR"
        human_required = False
    elif req.false_positive_rationale and req.reviewer_id:
        verdict = "FALSE_POSITIVE_DOCUMENTED"
        human_required = False
    else:
        verdict = "POTENTIAL_MATCH"
        human_required = True

    screening_id = f"SCR-{uuid.uuid4().hex[:10].upper()}"
    # Do NOT include raw query_name in the hashed audit receipt (privacy minimization)
    canonical = json.dumps(
        {
            "screening_id": screening_id,
            "subject_ref": req.subject_ref,
            "verdict": verdict,
            "match_ids": [m.entity_id for m in matches],
            "reviewer_id": req.reviewer_id,
            "screening_status": screening_status,
            "unavailable_reason": unavailable_reason,
        },
        sort_keys=True,
    ).encode("utf-8")
    return SanctionsScreenResult(
        screening_id=screening_id,
        subject_ref=req.subject_ref,
        verdict=verdict,
        matches=matches,
        human_review_required=human_required,
        evidence_sha256=hashlib.sha256(canonical).hexdigest(),
        screening_status=screening_status,
        unavailable_reason=unavailable_reason,
    )


# ------------------------------------------------------------------------------
# KYC Drift Detection
# ------------------------------------------------------------------------------


class KYCDriftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    journey_id: str = Field(..., min_length=1, max_length=120)
    approved_controls: list[str] = Field(..., min_length=1)
    active_controls: list[str]


class KYCDriftResult(BaseModel):
    journey_id: str
    drift_detected: bool
    missing_controls: list[str]
    added_unapproved_controls: list[str]
    human_review_required: bool


def detect_kyc_drift(req: KYCDriftRequest) -> KYCDriftResult:
    approved = set(req.approved_controls)
    active = set(req.active_controls)
    missing = sorted(approved - active)
    added = sorted(active - approved)
    drift = bool(missing or added)
    return KYCDriftResult(
        journey_id=req.journey_id,
        drift_detected=drift,
        missing_controls=missing,
        added_unapproved_controls=added,
        human_review_required=drift,
    )


# ------------------------------------------------------------------------------
# Regulator-Ready Case File (tokenized, hash-logged)
# ------------------------------------------------------------------------------


class KYCCaseFileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject_ref: str = Field(..., min_length=1, max_length=120)
    risk_tier: CustomerRiskTier
    documents: list[str] = Field(default_factory=list)
    screening_ids: list[str] = Field(default_factory=list)
    decisions: list[dict[str, Any]] = Field(default_factory=list)
    reviewer_id: str = Field(..., min_length=1, max_length=120)
    rule_citations: list[str] = Field(default_factory=list)


class KYCCaseFile(BaseModel):
    case_id: str
    tenant_id: str
    subject_ref: str
    risk_tier: CustomerRiskTier
    documents: list[str]
    screening_ids: list[str]
    decisions: list[dict[str, Any]]
    reviewer_id: str
    rule_citations: list[str]
    created_at: str
    case_sha256: str


def build_kyc_case_file(tenant_id: str, req: KYCCaseFileRequest) -> KYCCaseFile:
    case_id = f"CASE-{uuid.uuid4().hex[:10].upper()}"
    created_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "case_id": case_id,
        "tenant_id": tenant_id,
        "subject_ref": req.subject_ref,
        "risk_tier": req.risk_tier.value,
        "documents": sorted(req.documents),
        "screening_ids": sorted(req.screening_ids),
        "decisions": req.decisions,
        "reviewer_id": req.reviewer_id,
        "rule_citations": sorted(req.rule_citations),
        "created_at": created_at,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    return KYCCaseFile(**payload, case_sha256=digest)
