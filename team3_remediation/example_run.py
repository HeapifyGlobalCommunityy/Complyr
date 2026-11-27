"""
Complyr Team 3: End-to-End Simulation Run
Demonstrates:
1. Receiving an impact payload from Team 2.
2. Remediation Agent synthesizing policies, controls, Jira tickets, and tests.
3. Human Review Agent routing to CRO, CISO, and General Counsel.
4. Recording human approvals and generating tamper-evident hash for Evidence Vault.
"""

import json
from schemas import ImpactAssessmentInput, RiskSeverity, ReviewStatus
from remediation_agent import RemediationAgent
from human_review import HumanReviewAgent


def run_simulation():
    print("================================================================================")
    print("COMPLYR TEAM 3: REMEDIATION AGENT & HUMAN REVIEW SIMULATION")
    print("================================================================================\n")

    # 1. UPSTREAM IMPACT PAYLOAD (As produced by Team 2 & verified by Verifier Agent)
    sample_impact = ImpactAssessmentInput(
        impact_id="IMP-2026-RBI-0492",
        regulation_source="RBI Master Direction - Digital Lending Directions, 2025 Updates",
        clause_id="Clause 4.2 & Section 7 (LSP Data Privacy & Cross-Border Restrictions)",
        clause_text=(
            "Regulated Entities shall ensure that any Lending Service Provider (LSP) engaged "
            "by them does not store personal data of borrowers except basic minimal data (name, address, email) "
            "and all customer data shall strictly remain localized within India."
        ),
        citations=["rbi:dld:2025#clause-4.2", "rbi:outsourcing:2024#sec-8"],
        nbfc_layer="middle_layer",
        impacted_product="personal_loan_dla",
        impacted_journey="onboarding",
        impacted_vendor="lsp_fintech_partner_xyz",
        impacted_components=["consent_screen", "lsp_agreement", "cic_reporting_workflow"],
        gap_description=(
            "LSP partner XYZ currently streams device telemetry and user data to an offshore analytics "
            "cluster, and the vendor agreement lacks mandatory RBI data localization clauses."
        ),
        risk_severity=RiskSeverity.HIGH,
        compliance_deadline="2026-12-31",
        verification_confidence=0.96
    )

    print(f"[*] Received Impact Assessment from Team 2:")
    print(f"    - Impact ID:    {sample_impact.impact_id}")
    print(f"    - Regulation:   {sample_impact.regulation_source}")
    print(f"    - Target:       Product='{sample_impact.impacted_product}' | Vendor='{sample_impact.impacted_vendor}'")
    print(f"    - Severity:     {sample_impact.risk_severity.value}")
    print(f"    - Confidence:   {sample_impact.verification_confidence * 100:.1f}%\n")

    # 2. RUN REMEDIATION AGENT
    review_engine = HumanReviewAgent()
    remediation_agent = RemediationAgent(human_review_agent=review_engine)

    print("[*] Remediation Agent generating actionable plan...")
    plan = remediation_agent.generate_remediation_plan(sample_impact)

    print(f"\n[+] Remediation Plan Generated: {plan.remediation_id}")
    print(f"    - Status:           {plan.review_status.value}")
    print(f"    - Immutable Hash:   {plan.audit_hash[:16]}... (SHA-256 for Evidence Vault)")
    print(f"    - Review Required:  {plan.human_review_required}")
    print(f"    - Assigned Roles:   {plan.assigned_reviewers}")

    # Inspect Artifacts
    print("\n--- 1. GENERATED POLICY / CONTRACT REDLINES ---")
    for r in plan.policy_redlines:
        print(f" Target Document:  {r.document_target}")
        print(f" Target Clause:    {r.target_clause_ref}")
        print(f" Proposed Text:    \"{r.proposed_clause_text}\"")
        print(f" Citations:        {r.citations}")
        print()

    print("--- 2. GENERATED ENGINEERING TICKETS (JIRA) ---")
    for t in plan.tickets:
        print(f" Ticket ID:        {t.ticket_id} [{t.priority.value}]")
        print(f" Title:            {t.title}")
        print(f" Assignee Role:    {t.assignee_role}")
        print(" Acceptance Criteria:")
        for ac in t.acceptance_criteria:
            print(f"   • {ac}")
        print()

    print("--- 3. GENERATED COMPLIANCE TEST CASES ---")
    for tc in plan.test_cases:
        print(f" Test ID:          {tc.test_id} ({tc.test_type})")
        print(f" Title:            {tc.title}")
        print(f" Expected Result:  {tc.expected_result}")
        print()

    print("--- 4. VENDOR DUE DILIGENCE / ATTESTATION ---")
    for v in plan.vendor_items:
        print(f" Vendor:           {v.vendor_target}")
        print(f" Inquiry:          {v.question_text}")
        print(f" Evidence Needed:  {v.acceptable_evidence}")
        print()

    # 3. SIMULATE HUMAN-IN-THE-LOOP APPROVAL FLOW
    print("================================================================================")
    print("[*] Simulating Governance & Human Review Gate...")
    print("================================================================================")

    # Reviewer 1: General Counsel signs off on legal contract redlines
    print("\n[>>] Submitting approval from General Counsel...")
    plan = review_engine.record_decision(
        plan=plan,
        reviewer_name="Meera Sen, Advocate",
        reviewer_role="GENERAL_COUNSEL",
        decision=ReviewStatus.APPROVED,
        comments="Contract redlines for Clause 7.2 of LSP agreement verified against RBI DLD 2025."
    )
    print(f"     Status after GC approval: {plan.review_status.value}")

    # Reviewer 2: CISO signs off on data localization & security architecture
    print("\n[>>] Submitting approval from Chief Information Security Officer...")
    plan = review_engine.record_decision(
        plan=plan,
        reviewer_name="Vikram Joshi, CISO",
        reviewer_role="CHIEF_INFORMATION_SECURITY_OFFICER",
        decision=ReviewStatus.APPROVED,
        comments="Localization control verified. LSP must provide AWS Mumbai data residency certificate."
    )
    print(f"     Status after CISO approval: {plan.review_status.value}")

    # Reviewer 3: Chief Risk Officer signs off on operational changes
    print("\n[>>] Submitting approval from Chief Risk Officer...")
    plan = review_engine.record_decision(
        plan=plan,
        reviewer_name="Ananya Sharma, CRO",
        reviewer_role="CHIEF_RISK_OFFICER",
        decision=ReviewStatus.APPROVED,
        comments="Approved. Forward tickets to engineering and trigger vendor questionnaire."
    )
    print(f"     Status after CRO approval: {plan.review_status.value}")

    # Final Summary
    print("\n================================================================================")
    print(f"[SUCCESS] Plan {plan.remediation_id} is FULLY APPROVED and ready for automated dispatch!")
    print(f"          Total audit log entries recorded: {len(review_engine.decisions_log)}")
    for d in review_engine.decisions_log:
        print(f"          - [{d.timestamp.strftime('%H:%M:%S')}] {d.reviewer_role} ({d.reviewer_name}): {d.decision.value}")
    print("================================================================================")


if __name__ == "__main__":
    run_simulation()
