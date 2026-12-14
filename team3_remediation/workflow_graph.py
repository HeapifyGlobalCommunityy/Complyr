"""
Complyr Team 3: LangGraph-Style State Machine for Remediation Agent
Implements:
1. Stateful workflow (RemediationState)
2. Nodes: Draft -> Human Review -> Dispatch
3. Cycles: Re-drafting when Human Review requests changes
4. Checkpointing: Saving state for long-running human approvals
"""

from typing import Dict, Any, Optional, List
from datetime import datetime, timezone

try:
    from .schemas import (
        ImpactAssessmentInput,
        RemediationPlan,
        ReviewStatus,
        RiskSeverity
    )
    from .remediation_agent import RemediationAgent
    from .human_review import HumanReviewAgent
except ImportError:
    from schemas import (
        ImpactAssessmentInput,
        RemediationPlan,
        ReviewStatus,
        RiskSeverity
    )
    from remediation_agent import RemediationAgent
    from human_review import HumanReviewAgent


class RemediationState:
    """State container passed between all nodes in the workflow."""
    def __init__(self, impact_input: ImpactAssessmentInput):
        self.impact_input: ImpactAssessmentInput = impact_input
        self.plan: Optional[RemediationPlan] = None
        self.iteration: int = 1
        self.human_decision: Optional[ReviewStatus] = None
        self.reviewer_feedback: Optional[str] = None
        self.dispatched: bool = False
        self.history: List[str] = []

    def log(self, event: str):
        timestamp = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
        self.history.append(f"[{timestamp}] {event}")


class RemediationGraphWorkflow:
    """Orchestrator for the Remediation Agent using a cyclical StateGraph pattern."""

    def __init__(self):
        self.remediation_agent = RemediationAgent()
        self.human_review_agent = HumanReviewAgent()

    # --- NODE 1: DRAFTING NODE ---
    def node_draft_remediation(self, state: RemediationState) -> RemediationState:
        state.log(f"Entering 'draft' node (Iteration #{state.iteration})")

        # If looping back with feedback, incorporate reviewer comments
        if state.reviewer_feedback:
            state.log(f"Incorporating human feedback: '{state.reviewer_feedback}'")
            # Update gap description to include feedback for re-drafting
            state.impact_input.gap_description += f"\n[Reviewer Modification Request: {state.reviewer_feedback}]"

        # Generate the structured remediation plan
        state.plan = self.remediation_agent.generate_remediation_plan(state.impact_input)
        if state.plan.revision != state.iteration:
            state.plan.revision = state.iteration
            state.plan.audit_hash = self.human_review_agent.compute_plan_hash(state.plan)
        state.log(
            f"Remediation plan {state.plan.remediation_id} (rev {state.plan.revision}) drafted. "
            f"Status: {state.plan.review_status.value}"
        )
        return state

    # --- NODE 2: HUMAN REVIEW GATE (PAUSE / CHECKPOINT NODE) ---
    def node_human_review_gate(
        self,
        state: RemediationState,
        reviewer_name: str,
        reviewer_role: str,
        decision: ReviewStatus,
        comments: str
    ) -> RemediationState:
        state.log(f"Reviewer {reviewer_name} ({reviewer_role}) submitted decision: {decision.value}")
        state.human_decision = decision
        state.reviewer_feedback = comments

        # Record the decision in the audit state machine
        state.plan = self.human_review_agent.record_decision(
            plan=state.plan,
            reviewer_name=reviewer_name,
            reviewer_role=reviewer_role,
            decision=decision,
            comments=comments
        )
        return state

    # --- NODE 3: DISPATCH NODE (JIRA & EVIDENCE VAULT) ---
    def node_dispatch_remediation(self, state: RemediationState) -> RemediationState:
        state.log("Entering 'dispatch' node: Dispatching approved tickets and controls...")
        
        # Simulate dispatching to Jira and Evidence Vault
        for ticket in state.plan.tickets:
            state.log(f"Dispatched Jira ticket '{ticket.title}' to project '{ticket.project_key}'")
            
        state.plan.review_status = ReviewStatus.DISPATCHED
        state.dispatched = True
        state.log("All artifacts dispatched. Workflow execution completed successfully.")
        return state

    # --- CONDITIONAL ROUTER (EDGES) ---
    def route_after_review(self, state: RemediationState) -> str:
        """Determines the next step based on the human decision."""
        if state.plan.review_status == ReviewStatus.APPROVED:
            return "dispatch"
        elif state.human_decision == ReviewStatus.CHANGES_REQUESTED:
            state.iteration += 1
            return "redraft"  # Loop back!
        elif state.plan.review_status == ReviewStatus.PENDING_APPROVAL:
            return "await_further_approvals"
        else:
            return "terminate"  # Rejected


def run_graph_demonstration():
    print("================================================================================")
    print("COMPLYR REMEDIATION STATE GRAPH: CYCLICAL WORKFLOW DEMO")
    print("================================================================================\n")

    # Sample input gap from Team 2
    impact = ImpactAssessmentInput(
        impact_id="IMP-2026-DLD-01",
        regulation_source="RBI Digital Lending Directions 2025",
        clause_id="Clause 4.2",
        clause_text="All borrower data must be stored exclusively in India.",
        citations=["rbi:dld:2025#clause-4.2"],
        nbfc_layer="middle_layer",
        impacted_product="personal_loan_dla",
        impacted_journey="onboarding",
        impacted_vendor="lsp_partner_abc",
        impacted_components=["lsp_agreement"],
        gap_description="Vendor contract permits offshore backup storage.",
        risk_severity=RiskSeverity.HIGH,
        compliance_deadline="2026-12-31",
        verification_confidence=0.95
    )

    workflow = RemediationGraphWorkflow()
    state = RemediationState(impact)

    # 1. First iteration: Draft
    print("[1] Executing Node: Draft Remediation...")
    state = workflow.node_draft_remediation(state)

    # 2. Human Reviewer requests changes (Cyclic loop test)
    print("\n[2] Executing Node: Human Review Gate (Simulating 'CHANGES REQUESTED')...")
    state = workflow.node_human_review_gate(
        state=state,
        reviewer_name="Meera Sen",
        reviewer_role="GENERAL_COUNSEL",
        decision=ReviewStatus.CHANGES_REQUESTED,
        comments="Please add a specific clause requiring vendor to submit quarterly audit certificates."
    )

    # Route decision
    next_step = workflow.route_after_review(state)
    print(f"    --> Next Step Determined by Router: '{next_step}'")

    if next_step == "redraft":
        print("\n[3] Looping back to Node: Draft Remediation (Iteration #2 with feedback)...")
        state = workflow.node_draft_remediation(state)

        # Reviewers approve dynamically based on assigned roles
        print(f"\n[4] Executing Node: Human Review Gate (Simulating Multi-Role Approvals for {state.plan.assigned_reviewers})...")
        for role in state.plan.assigned_reviewers:
            name = f"Officer ({role})"
            state = workflow.node_human_review_gate(
                state=state,
                reviewer_name=name,
                reviewer_role=role,
                decision=ReviewStatus.APPROVED,
                comments=f"Verified and approved by {role}."
            )

        next_step = workflow.route_after_review(state)
        print(f"    --> Next Step Determined by Router: '{next_step}'")

        if next_step == "dispatch":
            print("\n[5] Executing Node: Dispatch...")
            state = workflow.node_dispatch_remediation(state)

    print("\n================================================================================")
    print("WORKFLOW EXECUTION AUDIT TRAIL:")
    for h in state.history:
        print(" ", h)
    print("================================================================================")


if __name__ == "__main__":
    run_graph_demonstration()
