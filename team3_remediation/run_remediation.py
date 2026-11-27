"""
================================================================================
COMPLYR: TEAM 3 - REMEDIATION AGENT (MULTI-SCENARIO RUNNER)
================================================================================
Task T23: Draft policy clause updates and control changes
Task T24: Generate tickets (Jira / ServiceNow format) and control test cases
Task T25: Draft vendor questionnaire items
Task T26: Routing rules & Cryptographic Evidence Vault Hash
"""

import sys
import os

try:
    from team3_remediation.schemas import ImpactAssessmentInput, RiskSeverity, ReviewStatus
    from team3_remediation.remediation_agent import RemediationAgent
    from team3_remediation.human_review import HumanReviewAgent
except ImportError:
    from schemas import ImpactAssessmentInput, RiskSeverity, ReviewStatus
    from remediation_agent import RemediationAgent
    from human_review import HumanReviewAgent


def get_scenario_1_digital_lending() -> ImpactAssessmentInput:
    """Scenario 1: RBI Digital Lending Directions - LSP Data Localization & Consent"""
    return ImpactAssessmentInput(
        impact_id="IMP-RBI-2026-DLD-01",
        regulation_source="RBI Master Direction on Digital Lending (2025 Amendment)",
        clause_id="Clause 4.2 & Section 7 (LSP Data Privacy & Localization)",
        clause_text=(
            "No Lending Service Provider (LSP) shall store personal borrower data, "
            "and all customer transaction data and telemetry must reside exclusively within India."
        ),
        citations=["rbi:dld:2025#clause-4.2", "rbi:outsourcing:2024#sec-8"],
        nbfc_layer="middle_layer",
        impacted_product="Personal Loan App (DLA)",
        impacted_journey="Customer Onboarding & Consent",
        impacted_vendor="FastFintech Tech Pvt Ltd (LSP Partner)",
        impacted_components=["consent_screen", "lsp_agreement", "cic_reporting_workflow"],
        gap_description=(
            "LSP partner FastFintech currently streams device logs and location data to an offshore "
            "analytics server in US-East. Also, our partner contract lacks explicit RBI localization clauses."
        ),
        risk_severity=RiskSeverity.HIGH,
        compliance_deadline="2026-12-31",
        verification_confidence=0.96
    )


def get_scenario_2_video_kyc() -> ImpactAssessmentInput:
    """Scenario 2: RBI Master Direction on KYC - V-CIP Geotagging & Spoof Prevention"""
    return ImpactAssessmentInput(
        impact_id="IMP-RBI-2026-KYC-02",
        regulation_source="RBI Master Direction - Know Your Customer (KYC) Directions, 2025",
        clause_id="Section 18 (V-CIP Live Geotagging & Anti-Spoofing Controls)",
        clause_text=(
            "Regulated Entities must ensure Video-based Customer Identification Process (V-CIP) "
            "incorporates mandatory live geotagging within India and certified presentation attack "
            "detection (PAD) to prevent facial spoofing and deepfakes."
        ),
        citations=["rbi:kyc:2025#section-18", "pmla:rules:2024#rule-9"],
        nbfc_layer="middle_layer",
        impacted_product="Instant Credit Line App",
        impacted_journey="Video KYC (V-CIP) Customer Verification",
        impacted_vendor="QuickVerify AI Ltd (Video KYC SDK Provider)",
        impacted_components=["v_cip_workflow", "vendor_sdk", "customer_onboarding"],
        gap_description=(
            "V-CIP onboarding SDK allows users to proceed without GPS coordinate validation, "
            "and vendor QuickVerify AI lacks ISO 30107-3 Level 2 anti-spoofing certification."
        ),
        risk_severity=RiskSeverity.HIGH,
        compliance_deadline="2026-11-30",
        verification_confidence=0.98
    )


def main():
    print("================================================================================")
    print("🚀 COMPLYR REMEDIATION AGENT (TEAM 3: TASKS T23, T24, T25, T26)")
    print("================================================================================\n")
    print("Select an RBI Regulatory Compliance Gap Scenario:")
    print("  [1] RBI Digital Lending Directions (LSP Data Localization & Consent)")
    print("  [2] RBI Master Direction on KYC (Video KYC / V-CIP Spoof Detection & Geotagging)")

    choice = "2"
    if len(sys.argv) > 1:
        choice = sys.argv[1].strip()
    else:
        # Default to Scenario 2 to showcase the new Video KYC power
        choice = "2"

    if choice == "1":
        input_gap = get_scenario_1_digital_lending()
        print("\n🔹 Selected Scenario 1: Digital Lending & LSP Localization\n")
    else:
        input_gap = get_scenario_2_video_kyc()
        print("\n🔹 Selected Scenario 2: Video KYC (V-CIP) & Anti-Spoofing\n")

    # 1. RUN REMEDIATION AGENT & HUMAN REVIEW GATE (Tasks T23-T29)
    review_engine = HumanReviewAgent()
    agent = RemediationAgent(human_review_agent=review_engine)
    plan = agent.generate_remediation_plan(input_gap)

    # Simulate Human Review Approvals (Task T28 & T29)
    print("\n🛡️  RECORDING EXECUTIVE SIGN-OFFS (TASK T29: WHO, WHEN, WHAT)...")
    reviewer_names = {
        "GENERAL_COUNSEL": "Meera Sen, Advocate",
        "CHIEF_RISK_OFFICER": "Ananya Sharma, CRO",
        "HEAD_OF_COMPLIANCE": "Rohan Mehta, Head of Compliance",
        "CHIEF_INFORMATION_SECURITY_OFFICER": "Vikram Joshi, CISO"
    }

    for role in plan.assigned_reviewers:
        name = reviewer_names.get(role, f"Authorized Signatory ({role})")
        plan = review_engine.record_decision(
            plan=plan,
            reviewer_name=name,
            reviewer_role=role,
            decision=ReviewStatus.APPROVED,
            comments=f"Verified and approved by {role} in accordance with {input_gap.regulation_source}."
        )
        print(f"   ✔ [{role}] {name} approved with timestamp and cryptographic signature.")

    # 2. PRINT OUTPUTS
    print("┌──────────────────────────────────────────────────────────────────────────────┐")
    print("│ ✅ TASK T23: DRAFT POLICY CLAUSE UPDATES & CONTROL CHANGES                    │")
    print("└──────────────────────────────────────────────────────────────────────────────┘")
    for idx, r in enumerate(plan.policy_redlines, 1):
        print(f" [Redline #{idx}] Document: {r.document_target}")
        print(f"  Target Clause:    {r.target_clause_ref}")
        print(f"  Current Text:     \"{r.current_clause_text}\"")
        print(f"  Proposed Redline: \"{r.proposed_clause_text}\"")
        print(f"  Citations:        {r.citations}")
        print()

    for idx, c in enumerate(plan.control_specifications, 1):
        print(f" [Control Change #{idx}] Control ID: {c.control_id}")
        print(f"  Title:            {c.title}")
        print(f"  Type / Frequency: {c.control_type} | {c.frequency}")
        print(f"  Audit Evidence:   {c.evidence_required}")
        print()

    print("┌──────────────────────────────────────────────────────────────────────────────┐")
    print("│ ✅ TASK T24: GENERATE TICKETS (JIRA) & CONTROL TEST CASES                    │")
    print("└──────────────────────────────────────────────────────────────────────────────┘")
    for idx, t in enumerate(plan.tickets, 1):
        print(f" [Jira Ticket #{idx}] Key: {t.project_key} | Priority: {t.priority.value}")
        print(f"  Title:            {t.title}")
        print(f"  Assignee Role:    {t.assignee_role}")
        print("  Acceptance Criteria:")
        for ac in t.acceptance_criteria:
            print(f"    ✔ {ac}")
        print()

    for idx, tc in enumerate(plan.test_cases, 1):
        print(f" [Test Case #{idx}] ID: {tc.test_id} ({tc.test_type})")
        print(f"  Title:            {tc.title}")
        print(f"  Expected Result:  {tc.expected_result}")
        print()

    print("┌──────────────────────────────────────────────────────────────────────────────┐")
    print("│ ✅ TASK T25: DRAFT VENDOR QUESTIONNAIRE ITEMS                                │")
    print("└──────────────────────────────────────────────────────────────────────────────┘")
    for idx, v in enumerate(plan.vendor_items, 1):
        print(f" [Vendor Inquiry #{idx}] Target: {v.vendor_target}")
        print(f"  Topic:            {v.requirement_topic}")
        print(f"  Question:         \"{v.question_text}\"")
        print(f"  Acceptable Proof: {v.acceptable_evidence}")
        print()

    print("┌──────────────────────────────────────────────────────────────────────────────┐")
    print("│ 🛡️  TASK T26: HUMAN REVIEW ROUTING & IMMUTABLE EVIDENCE AUDIT                │")
    print("└──────────────────────────────────────────────────────────────────────────────┘")
    print(f" • Review Status:        {plan.review_status.value}")
    print(f" • Mandatory Approvers:  {plan.assigned_reviewers}")
    print(f" • Evidence Vault Hash:  {plan.audit_hash} (SHA-256 Tamper-Proof)")
    print()

    # 3. EXPORT ARTIFACTS
    json_path = "remediation_plan_output.json"
    with open(json_path, "w", encoding="utf-8") as f:
        f.write(plan.model_dump_json(indent=2))

    dossier_path = "remediation_dossier.html"
    agent.export_html_word_dossier(plan, dossier_path)

    print("================================================================================")
    print(f"💾 JSON Output Saved:      {json_path}")
    print(f"📄 Visual Dossier Created:  {dossier_path} (Open in Chrome or MS Word!)")
    print("🎉 ALL TASKS (T23, T24, T25, T26) EXECUTED SUCCESSFULLY!")
    print("================================================================================")


if __name__ == "__main__":
    main()
