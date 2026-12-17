"""
Complyr Team 3: Human Review Agent & Governance Loop
Ensures strict compliance with Principle 2: 'Humans stay accountable'
and Principle 6: 'Everything is versioned, timestamped and hash logged'.
"""

import hashlib
import json
import uuid
from datetime import datetime
from typing import List, Optional, Dict
from pydantic import BaseModel, Field

try:
    from .schemas import RemediationPlan, ReviewStatus, RiskSeverity, ReviewDecision
except ImportError:
    from schemas import RemediationPlan, ReviewStatus, RiskSeverity, ReviewDecision

# The only outcomes a human reviewer may record on a plan.
REVIEWER_DECISIONS = frozenset({ReviewStatus.APPROVED, ReviewStatus.REJECTED, ReviewStatus.CHANGES_REQUESTED})


class ReviewStateError(Exception):
    """Decision conflicts with the plan's current review state (e.g. plan already closed)."""


class ReviewDecision(BaseModel):
    decision_id: str
    remediation_id: str
    reviewer_name: str
    reviewer_role: str  # e.g. "CHIEF_RISK_OFFICER", "GENERAL_COUNSEL", "CISO"
    decision: ReviewStatus  # APPROVED, CHANGES_REQUESTED, REJECTED
    comments: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    signature_hash: Optional[str] = None


class HumanReviewAgent:
    """Manages routing, escalation, and approval state machines for Remediation Plans."""

    def __init__(self):
        # In a full system, this interfaces with DB / Audit Vault
        self.decisions_log: List[ReviewDecision] = []

    def determine_required_reviewers(
        self,
        plan: RemediationPlan,
        severity: RiskSeverity,
        confidence_score: float = 0.95
    ) -> List[str]:
        """Calculates which executive and management roles must sign off

        based strictly on Confidence Score and Risk Severity (Task T26):
        - LOW CONFIDENCE (< 0.80): No approval permitted, blocked for manual verification
        - HIGH CONFIDENCE + HIGH/CRITICAL RISK: Quorum of ALL 3 Executives (CRO, GC, Head of Compliance)
        - MEDIUM RISK / MEDIUM CONFIDENCE: Single approver (COMPLIANCE_MANAGER)
        - LOW RISK: Auto-approved without blocking (No approval required)
        """
        # RULE 1: LOW CONFIDENCE -> AI is unsure of the RBI rule, block automated approval!
        if confidence_score < 0.80:
            plan.review_status = ReviewStatus.BLOCKED_LOW_CONFIDENCE
            return []

        # RULE 2: HIGH CONFIDENCE (>= 0.85) + HIGH/CRITICAL RISK -> Mandate ALL 3 Executives!
        if severity in (RiskSeverity.HIGH, RiskSeverity.CRITICAL) and confidence_score >= 0.85:
            return ["CHIEF_RISK_OFFICER", "GENERAL_COUNSEL", "HEAD_OF_COMPLIANCE"]

        # RULE 3: MEDIUM RISK or MEDIUM CONFIDENCE -> Only ONE approver!
        elif severity == RiskSeverity.MEDIUM or (0.80 <= confidence_score < 0.85):
            return ["COMPLIANCE_MANAGER"]

        # RULE 4: LOW RISK -> Auto-approved
        else:
            return []

    def compute_plan_hash(self, plan: RemediationPlan) -> str:
        """Generates a cryptographic SHA-256 hash representing the immutable plan state."""
        # Serialize normalized dictionary
        serialized = plan.model_dump_json(exclude={"audit_hash", "review_status"})
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def route_for_review(
        self,
        plan: RemediationPlan,
        severity: RiskSeverity,
        confidence_score: float = 0.95
    ) -> RemediationPlan:
        """Transitions plan into appropriate approval state based on confidence & risk:
        - LOW CONFIDENCE (< 0.80): BLOCKED_LOW_CONFIDENCE, no approval allowed
        - LOW RISK: Auto-approved immediately, human_review_required = False
        - MEDIUM: PENDING_APPROVAL, single sign-off required (COMPLIANCE_MANAGER)
        - HIGH / CRITICAL: PENDING_APPROVAL, triple-control quorum (CRO, GC, Head of Compliance)
        """
        reviewers = self.determine_required_reviewers(plan, severity, confidence_score)
        plan.assigned_reviewers = reviewers

        if confidence_score < 0.80:
            plan.human_review_required = True
            plan.review_status = ReviewStatus.BLOCKED_LOW_CONFIDENCE
        elif severity == RiskSeverity.LOW:
            plan.human_review_required = False
            plan.review_status = ReviewStatus.APPROVED
        else:
            plan.human_review_required = True
            plan.review_status = ReviewStatus.PENDING_APPROVAL

        plan.audit_hash = self.compute_plan_hash(plan)
        return plan

    def record_decision(
        self,
        plan: RemediationPlan,
        reviewer_name: str,
        reviewer_role: str,
        decision: ReviewStatus,
        comments: str
    ) -> RemediationPlan:
        """Records a human review decision and updates the plan status."""
        if decision not in REVIEWER_DECISIONS:
            raise ValueError(f"Decision must be one of {sorted(d.value for d in REVIEWER_DECISIONS)}, got '{decision.value}'")
        if reviewer_role not in plan.assigned_reviewers:
            raise PermissionError(f"Role '{reviewer_role}' is not in the assigned reviewers list: {plan.assigned_reviewers}")
        if plan.review_status != ReviewStatus.PENDING_APPROVAL:
            raise ReviewStateError(f"Plan is '{plan.review_status.value}'; decisions are only accepted while PENDING_APPROVAL")
        if any(d.reviewer_role == reviewer_role for d in plan.review_decisions):
            raise ReviewStateError(f"Role '{reviewer_role}' has already recorded a decision on this plan")

        # Compute signature hash for tamper-evident audit
        sig_input = f"{plan.remediation_id}:{plan.audit_hash}:{reviewer_name}:{reviewer_role}:{decision.value}:{comments}"
        sig_hash = hashlib.sha256(sig_input.encode("utf-8")).hexdigest()

        review_entry = ReviewDecision(
            # Globally unique: decision_id is the primary key of remediation_decisions.
            decision_id=f"DEC-{uuid.uuid4().hex[:16].upper()}",
            remediation_id=plan.remediation_id,
            reviewer_name=reviewer_name,
            reviewer_role=reviewer_role,
            decision=decision,
            comments=comments,
            signature_hash=sig_hash
        )
        self.decisions_log.append(review_entry)
        plan.review_decisions.append(review_entry)

        if decision == ReviewStatus.APPROVED:
            # Check both persisted plan.review_decisions and in-memory log so quorum survives restarts
            approving_roles = {
                d.reviewer_role
                for d in plan.review_decisions
                if d.decision == ReviewStatus.APPROVED
            }
            if set(plan.assigned_reviewers).issubset(approving_roles):
                plan.review_status = ReviewStatus.APPROVED
        elif decision == ReviewStatus.CHANGES_REQUESTED:
            plan.review_status = ReviewStatus.CHANGES_REQUESTED
        elif decision == ReviewStatus.REJECTED:
            plan.review_status = ReviewStatus.REJECTED

        return plan
