"""
Complyr Team 3: Human Review Agent & Governance Loop
Ensures strict compliance with Principle 2: 'Humans stay accountable'
and Principle 6: 'Everything is versioned, timestamped and hash logged'.
"""

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import List

try:
    from .schemas import RemediationPlan, ReviewStatus, RiskSeverity, ReviewDecision
except ImportError:
    from schemas import RemediationPlan, ReviewStatus, RiskSeverity, ReviewDecision

# The only outcomes a human reviewer may record on a plan.
REVIEWER_DECISIONS = frozenset({ReviewStatus.APPROVED, ReviewStatus.REJECTED, ReviewStatus.CHANGES_REQUESTED})
ALLOWED_REVIEW_DECISIONS = REVIEWER_DECISIONS


class ReviewStateError(ValueError):
    """Decision conflicts with the plan's current review state (e.g. plan already closed)."""


class HumanReviewAgent:
    """Manages routing, escalation, and approval state machines for Remediation Plans."""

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
        serialized = plan.model_dump_json(exclude={"audit_hash"})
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
            raise ValueError(
                f"Invalid reviewer decision '{decision.value if isinstance(decision, ReviewStatus) else decision}'. "
                "Allowed decisions are: APPROVED, REJECTED, CHANGES_REQUESTED."
            )

        if reviewer_role not in plan.assigned_reviewers:
            raise PermissionError(f"Role '{reviewer_role}' is not in the assigned reviewers list: {plan.assigned_reviewers}")
        if plan.review_status != ReviewStatus.PENDING_APPROVAL:
            raise ReviewStateError(
                f"Plan '{plan.remediation_id}' is '{plan.review_status.value}'; decisions are only accepted while PENDING_APPROVAL"
            )
        if any(
            d.revision == plan.revision and d.reviewer_role == reviewer_role
            for d in plan.review_decisions
        ):
            raise ReviewStateError(
                f"Role '{reviewer_role}' has already recorded a decision on this plan for revision {plan.revision}"
            )

        if any(
            d.revision == plan.revision
            and d.reviewer_name.strip().casefold() == reviewer_name.strip().casefold()
            for d in plan.review_decisions
        ):
            raise ReviewStateError("The same reviewer cannot sign more than one role on a revision")

        decision_timestamp = datetime.now(timezone.utc)
        sig_payload = json.dumps(
            {
                "remediation_id": plan.remediation_id,
                "revision": plan.revision,
                "plan_audit_hash": plan.audit_hash,
                "reviewer_name": reviewer_name,
                "reviewer_role": reviewer_role,
                "decision": decision.value,
                "comments": comments,
                "timestamp": decision_timestamp.isoformat(),
            },
            sort_keys=True,
        )
        sig_hash = hashlib.sha256(sig_payload.encode("utf-8")).hexdigest()

        decision_id = f"DEC-{plan.remediation_id[:20]}-{len(plan.review_decisions) + 1:04d}-{uuid.uuid4().hex[:8].upper()}"

        review_entry = ReviewDecision(
            decision_id=decision_id,
            remediation_id=plan.remediation_id,
            revision=plan.revision,
            reviewer_name=reviewer_name,
            reviewer_role=reviewer_role,
            decision=decision,
            comments=comments,
            timestamp=decision_timestamp,
            signature_hash=sig_hash,
        )
        plan.review_decisions.append(review_entry)

        if decision == ReviewStatus.APPROVED:
            # Quorum counts only approvals recorded for the active plan revision
            approving_roles = {
                d.reviewer_role
                for d in plan.review_decisions
                if d.revision == plan.revision and d.decision == ReviewStatus.APPROVED
            }
            if set(plan.assigned_reviewers).issubset(approving_roles):
                plan.review_status = ReviewStatus.APPROVED
        elif decision == ReviewStatus.CHANGES_REQUESTED:
            plan.review_status = ReviewStatus.CHANGES_REQUESTED
        elif decision == ReviewStatus.REJECTED:
            plan.review_status = ReviewStatus.REJECTED

        plan.audit_hash = self.compute_plan_hash(plan)
        return plan

    def apply_revision(
        self,
        plan: RemediationPlan,
        reviewer_role: str,
        comments: str,
    ) -> RemediationPlan:
        """Incorporates reviewer change requests into a new revision and resets quorum."""
        if plan.review_status != ReviewStatus.CHANGES_REQUESTED:
            raise ValueError(
                f"Plan '{plan.remediation_id}' must be in CHANGES_REQUESTED state to apply a revision."
            )

        for ticket in plan.tickets:
            ticket.acceptance_criteria.append(
                f"Reviewer Revision ({reviewer_role}, rev {plan.revision}): {comments}"
            )

        plan.revision += 1
        plan.review_status = ReviewStatus.PENDING_APPROVAL
        plan.audit_hash = self.compute_plan_hash(plan)
        return plan
