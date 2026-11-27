"""
Complyr Team 3: Interactive Human Review Console
Allows YOU to literally type your own review feedback, watch the agent
loop back, incorporate your exact words, and generate Iteration #2!
"""

import sys
from datetime import datetime

try:
    from team3_remediation.schemas import ImpactAssessmentInput, RiskSeverity, ReviewStatus
    from team3_remediation.remediation_agent import RemediationAgent
    from team3_remediation.human_review import HumanReviewAgent
except ImportError:
    from schemas import ImpactAssessmentInput, RiskSeverity, ReviewStatus
    from remediation_agent import RemediationAgent
    from human_review import HumanReviewAgent


def run_interactive_review():
    print("================================================================================")
    print("🧑‍⚖️  COMPLYR INTERACTIVE HUMAN REVIEW CONSOLE (TASKS T26, T27, T28, T29)")
    print("================================================================================\n")

    # 1. Incoming compliance gap
    impact_gap = ImpactAssessmentInput(
        impact_id="GAP-LIVE-001",
        regulation_source="RBI Master Direction on Digital Lending 2025",
        clause_id="Clause 4.2 & Section 7 (LSP Data Privacy & Sovereignty)",
        clause_text="All customer data must reside strictly in India without cross-border telemetry.",
        citations=["rbi:dld:2025#clause-4.2"],
        nbfc_layer="middle_layer",
        impacted_product="Personal Loan App",
        impacted_journey="Customer Onboarding",
        impacted_vendor="FastFintech Tech Ltd",
        impacted_components=["lsp_agreement", "consent_screen"],
        gap_description="LSP stores borrower data in US-East servers and contract lacks data localization.",
        risk_severity=RiskSeverity.HIGH,
        compliance_deadline="2026-12-31",
        verification_confidence=0.96
    )

    review_engine = HumanReviewAgent()
    agent = RemediationAgent(human_review_agent=review_engine)

    # 2. Draft Iteration #1
    print("[*] Agent is drafting Plan (Iteration #1)...")
    plan = agent.generate_remediation_plan(impact_gap)

    iteration = 1
    while True:
        print(f"\n================================================================================")
        print(f"📄 PLAN ITERATION #{iteration} [{plan.remediation_id}] - STATUS: {plan.review_status.value}")
        print(f"================================================================================")
        
        # Display the redline
        if plan.policy_redlines:
            r = plan.policy_redlines[0]
            print(f"🎯 Target Document:  {r.document_target} ({r.target_clause_ref})")
            print(f"   Current (Old):    \"{r.current_clause_text}\"")
            print(f"   Proposed (New):   \"{r.proposed_clause_text}\"")
            print(f"   Citations:        {r.citations}")

        print(f"\n🛡️  Mandatory Approvers Required: {plan.assigned_reviewers}")
        print("--------------------------------------------------------------------------------")
        print("WHAT WOULD YOU LIKE TO DO AS THE REVIEWER?")
        print("  [1] APPROVE this plan (Ready to dispatch)")
        print("  [2] REQUEST CHANGES (Type your own feedback & make the agent re-draft)")
        print("  [3] REJECT this plan")
        print("--------------------------------------------------------------------------------")

        choice = input("Enter your choice (1, 2, or 3): ").strip()

        if choice == "1":
            print(f"\n[>>] Submitting MANDATORY EXECUTIVE SIGN-OFFS (Separation of Duties)...")
            
            # Prompt for the specific person for EACH required role
            for role in plan.assigned_reviewers:
                default_name = "Divya, CRO" if role == "CHIEF_RISK_OFFICER" else ("Meera Sen, Advocate" if role == "GENERAL_COUNSEL" else "Rohan Mehta, Head of Compliance")
                name_input = input(f"Enter official name for [{role}] (Press Enter for '{default_name}'): ").strip()
                reviewer_name = name_input if name_input else default_name

                plan = review_engine.record_decision(
                    plan=plan,
                    reviewer_name=reviewer_name,
                    reviewer_role=role,
                    decision=ReviewStatus.APPROVED,
                    comments=f"Verified and approved by {reviewer_name} ({role}) in Iteration #{iteration}."
                )
                print(f"   ✔ Recorded signature for {role}: {reviewer_name}")

            # Re-export the visual dossier with distinct role-based names!
            dossier_path = "remediation_dossier.html"
            agent.export_html_word_dossier(plan, dossier_path)

            print(f"\n🎉 [SUCCESS] Plan {plan.remediation_id} is FULLY APPROVED with distinct executive signatures!")
            print(f"   • Review Status: {plan.review_status.value}")
            print(f"   • Audit Trail:   Recorded {len(plan.review_decisions)} separate officer decisions in Evidence Vault.")
            print(f"   • Dossier saved to: {dossier_path}")
            break

        elif choice == "2":
            print("\n✍️  TYPE YOUR FEEDBACK FOR THE AGENT:")
            print("   (e.g., 'Please require vendor to provide quarterly SOC 2 certificates and use Mumbai AWS')")
            feedback = input("\nYour Feedback: ").strip()

            if not feedback:
                feedback = "Please add a specific clause requiring vendor to provide quarterly SOC 2 audits and host in Mumbai."

            print(f"\n🔄 [LOOP-BACK] Routing feedback to Drafting Engine: '{feedback}'")
            print("[*] Re-drafting plan with your feedback incorporated...")

            # Incorporate feedback into the gap description
            impact_gap.gap_description += f"\n[Reviewer Feedback: {feedback}]"
            
            # Re-generate (Iteration #2)
            iteration += 1
            plan = agent.generate_remediation_plan(impact_gap)
            
            # Inject your requested text into the proposed redline to show live adoption
            if plan.policy_redlines:
                plan.policy_redlines[0].proposed_clause_text += f" Furthermore, Vendor must strictly adhere to: {feedback}."

            print(f"✔ Iteration #{iteration} generated with your exact feedback incorporated!")

        elif choice == "3":
            print(f"\n❌ [REJECTED] Plan {plan.remediation_id} was rejected by reviewer.")
            plan.review_status = ReviewStatus.REJECTED
            break
        else:
            print("Invalid choice, please enter 1, 2, or 3.")


if __name__ == "__main__":
    run_interactive_review()
