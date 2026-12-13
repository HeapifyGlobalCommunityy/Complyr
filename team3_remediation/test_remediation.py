"""
Complyr Team 3: Automated Unit Test Suite (pytest)
Tests tasks T23, T24, T25, T26 against strict compliance assertions.
"""

import pytest
try:
    from team3_remediation.schemas import ImpactAssessmentInput, RiskSeverity, ReviewStatus
    from team3_remediation.remediation_agent import RemediationAgent
    from team3_remediation.human_review import HumanReviewAgent
except ImportError:
    from schemas import ImpactAssessmentInput, RiskSeverity, ReviewStatus
    from remediation_agent import RemediationAgent
    from human_review import HumanReviewAgent


@pytest.fixture
def agent():
    return RemediationAgent()


@pytest.fixture
def high_risk_gap():
    return ImpactAssessmentInput(
        impact_id="TEST-GAP-001",
        regulation_source="RBI Digital Lending Directions 2025",
        clause_id="Clause 4.2",
        clause_text="All borrower data must be localized in India.",
        citations=["rbi:dld:2025#clause-4.2"],
        nbfc_layer="middle_layer",
        impacted_product="personal_loan_dla",
        impacted_journey="onboarding",
        impacted_vendor="test_lsp_vendor",
        impacted_components=["lsp_agreement", "consent_screen"],
        gap_description="LSP stores borrower data outside India.",
        risk_severity=RiskSeverity.HIGH,
        compliance_deadline="2026-12-31",
        verification_confidence=0.95
    )


@pytest.fixture
def low_risk_gap():
    return ImpactAssessmentInput(
        impact_id="TEST-GAP-002",
        regulation_source="RBI Fair Practices Code",
        clause_id="Section 2.1",
        clause_text="Key Fact Statement font size must be legible.",
        citations=["rbi:fpc:2024#sec-2.1"],
        nbfc_layer="middle_layer",
        impacted_product="consumer_loan",
        impacted_journey="loan_agreement_display",
        gap_description="Font size of KFS disclosure is 9pt instead of 10pt.",
        risk_severity=RiskSeverity.LOW,
        compliance_deadline="2027-01-31",
        verification_confidence=0.90
    )


# -----------------------------------------------------------------------------
# TEST 1: Task T23 - Policy Redlines & Citations
# -----------------------------------------------------------------------------
def test_task_t23_policy_redlines_and_citations(agent, high_risk_gap):
    """Asserts that T23 generates legal redlines with verified RBI citations."""
    plan = agent.generate_remediation_plan(high_risk_gap)
    
    assert len(plan.policy_redlines) > 0, "Agent must generate at least 1 policy redline"
    redline = plan.policy_redlines[0]
    assert redline.proposed_clause_text != "", "Redline proposed text cannot be empty"
    assert "rbi:dld:2025#clause-4.2" in redline.citations, "Redline must carry exact RBI citation"
    assert len(plan.control_specifications) > 0, "Agent must generate control specifications"


# -----------------------------------------------------------------------------
# TEST 2: Task T24 - Jira Tickets & Acceptance Criteria
# -----------------------------------------------------------------------------
def test_task_t24_tickets_and_test_cases(agent, high_risk_gap):
    """Asserts that T24 creates Jira tickets with acceptance criteria and QA tests."""
    plan = agent.generate_remediation_plan(high_risk_gap)
    
    assert len(plan.tickets) > 0, "Agent must create at least 1 engineering ticket"
    ticket = plan.tickets[0]
    assert ticket.priority == RiskSeverity.HIGH, "Ticket priority must match risk severity"
    assert len(ticket.acceptance_criteria) >= 2, "Ticket must have multiple acceptance criteria"
    assert len(plan.test_cases) > 0, "Agent must generate compliance test cases"


# -----------------------------------------------------------------------------
# TEST 3: Task T25 - Vendor Questionnaire Inquiries
# -----------------------------------------------------------------------------
def test_task_t25_vendor_questionnaires(agent, high_risk_gap):
    """Asserts that T25 drafts vendor attestation inquiries if a vendor is impacted."""
    plan = agent.generate_remediation_plan(high_risk_gap)
    
    assert len(plan.vendor_items) > 0, "Agent must generate vendor questionnaire items"
    v_item = plan.vendor_items[0]
    assert v_item.vendor_target == "test_lsp_vendor"
    assert "India" in v_item.question_text


# -----------------------------------------------------------------------------
# TEST 4: Task T26 - Risk-Based Approver Routing
# -----------------------------------------------------------------------------
def test_task_t26_risk_routing_high_vs_low(agent, high_risk_gap, low_risk_gap):
    """Asserts that:
    - LOW: No approval required (Auto-approved immediately)
    - MEDIUM: Single approval required (COMPLIANCE_MANAGER)
    - HIGH: Triple-control approval required (CRO, GC, Head of Compliance)
    """
    # 1. HIGH RISK -> All 3 must approve
    high_plan = agent.generate_remediation_plan(high_risk_gap)
    assert high_plan.human_review_required is True
    assert high_plan.review_status == ReviewStatus.PENDING_APPROVAL
    assert set(high_plan.assigned_reviewers) == {"CHIEF_RISK_OFFICER", "GENERAL_COUNSEL", "HEAD_OF_COMPLIANCE"}

    # 2. MEDIUM RISK -> 1 person approval
    med_gap = low_risk_gap.model_copy()
    med_gap.risk_severity = RiskSeverity.MEDIUM
    med_plan = agent.generate_remediation_plan(med_gap)
    assert med_plan.human_review_required is True
    assert med_plan.review_status == ReviewStatus.PENDING_APPROVAL
    assert med_plan.assigned_reviewers == ["COMPLIANCE_MANAGER"]

    # 3. LOW RISK -> No approval needed, auto-approved
    low_plan = agent.generate_remediation_plan(low_risk_gap)
    assert low_plan.human_review_required is False
    assert low_plan.review_status == ReviewStatus.APPROVED
    assert len(low_plan.assigned_reviewers) == 0

    # 4. LOW CONFIDENCE (< 0.80) -> No approval permitted, blocked for manual verification
    unverified_gap = high_risk_gap.model_copy()
    unverified_gap.verification_confidence = 0.65
    unverified_plan = agent.generate_remediation_plan(unverified_gap)
    assert unverified_plan.review_status == ReviewStatus.BLOCKED_LOW_CONFIDENCE
    assert len(unverified_plan.assigned_reviewers) == 0


# -----------------------------------------------------------------------------
# TEST 5: Task T26 - Cryptographic Evidence Vault SHA-256 Hash
# -----------------------------------------------------------------------------
def test_evidence_vault_hash_is_valid_sha256(agent, high_risk_gap):
    """Asserts that every plan produces a valid 64-character SHA-256 hash."""
    plan = agent.generate_remediation_plan(high_risk_gap)
    
    assert plan.audit_hash is not None, "Audit hash must not be None"
    assert len(plan.audit_hash) == 64, "Audit hash must be a 64-character SHA-256 string"
    assert all(c in "0123456789abcdef" for c in plan.audit_hash), "Hash must be valid hexadecimal"


# -----------------------------------------------------------------------------
# TEST 6: Review state machine (who may decide, when, and how often)
# -----------------------------------------------------------------------------
try:
    from team3_remediation.human_review import ReviewStateError
except ImportError:
    from human_review import ReviewStateError


def _decide(agent, plan, role, decision):
    return agent.human_review_agent.record_decision(plan, "Reviewer", role, decision, "ok")


def test_decision_ids_are_unique_across_plans(agent, high_risk_gap):
    plan_a = agent.generate_remediation_plan(high_risk_gap)
    plan_b = agent.generate_remediation_plan(high_risk_gap)
    _decide(agent, plan_a, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    _decide(agent, plan_b, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    assert plan_a.review_decisions[0].decision_id != plan_b.review_decisions[0].decision_id


def test_only_reviewer_outcomes_are_accepted(agent, high_risk_gap):
    plan = agent.generate_remediation_plan(high_risk_gap)
    for invalid in (ReviewStatus.DISPATCHED, ReviewStatus.DRAFT, ReviewStatus.PENDING_APPROVAL):
        with pytest.raises(ValueError):
            _decide(agent, plan, "GENERAL_COUNSEL", invalid)
    assert plan.review_decisions == []


def test_same_role_cannot_sign_twice(agent, high_risk_gap):
    plan = agent.generate_remediation_plan(high_risk_gap)
    _decide(agent, plan, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    with pytest.raises(ReviewStateError):
        _decide(agent, plan, "GENERAL_COUNSEL", ReviewStatus.APPROVED)


def test_rejected_plan_cannot_be_approved_later(agent, high_risk_gap):
    plan = agent.generate_remediation_plan(high_risk_gap)
    _decide(agent, plan, "CHIEF_RISK_OFFICER", ReviewStatus.REJECTED)
    with pytest.raises(ReviewStateError):
        _decide(agent, plan, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    assert plan.review_status == ReviewStatus.REJECTED


def test_approved_plan_is_closed_to_further_decisions(agent, high_risk_gap):
    gap = high_risk_gap.model_copy()
    gap.risk_severity = RiskSeverity.MEDIUM
    plan = agent.generate_remediation_plan(gap)
    _decide(agent, plan, "COMPLIANCE_MANAGER", ReviewStatus.APPROVED)
    assert plan.review_status == ReviewStatus.APPROVED
    with pytest.raises(ReviewStateError):
        _decide(agent, plan, "COMPLIANCE_MANAGER", ReviewStatus.REJECTED)


def test_quorum_still_requires_all_three_executives(agent, high_risk_gap):
    plan = agent.generate_remediation_plan(high_risk_gap)
    _decide(agent, plan, "CHIEF_RISK_OFFICER", ReviewStatus.APPROVED)
    _decide(agent, plan, "GENERAL_COUNSEL", ReviewStatus.APPROVED)
    assert plan.review_status == ReviewStatus.PENDING_APPROVAL
    _decide(agent, plan, "HEAD_OF_COMPLIANCE", ReviewStatus.APPROVED)
    assert plan.review_status == ReviewStatus.APPROVED
