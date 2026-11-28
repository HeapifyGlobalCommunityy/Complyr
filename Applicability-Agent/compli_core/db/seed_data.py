"""
Complyr Synthetic Test Data Seeder
Populates SQLite database with:
- 5 distinct fictional NBFC profiles
- 5 distinct fictional regulatory frameworks covering clear applicability,
  exclusions, exceptions, multiple conditions, missing data, and ambiguity.
All data is explicitly marked is_demo_mode = True.
"""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from compli_core.db.database import init_database
from compli_core.db.repository import ComplyrRepository


def seed_database():
    init_database()

    # 1. Seed Fictional Companies
    existing_companies = ComplyrRepository.get_companies()
    if not existing_companies:
        companies_to_seed = [
            {
                "id": "nbfc-demo-01",
                "name": "NovaFin Digital Credit Ltd (Demo)",
                "registration_number": "N-14.DEMO01",
                "layer": "NBFC-BL",
                "is_deposit_taking": False,
                "asset_size_cr": 450.0,
                "products_offered": ["personal_loan", "instant_credit", "msme_loan"],
                "digital_lending_enabled": True,
                "uses_lending_service_providers": True,
                "customer_types": ["retail", "msme"],
                "geographies": ["pan_india"],
                "business_activities": ["digital_lending", "loan_origination_via_app"]
            },
            {
                "id": "nbfc-demo-02",
                "name": "Heritage Infra & Corporate Finance Ltd (Demo)",
                "registration_number": "B-05.DEMO02",
                "layer": "NBFC-ML",
                "is_deposit_taking": False,
                "asset_size_cr": 6500.0,
                "products_offered": ["infra_loan", "corporate_debt", "project_finance"],
                "digital_lending_enabled": False,
                "uses_lending_service_providers": False,
                "customer_types": ["corporate"],
                "geographies": ["pan_india"],
                "business_activities": ["syndicated_lending", "infrastructure_financing"]
            },
            {
                "id": "nbfc-demo-03",
                "name": "Swarna Suraksha Gold Loans Ltd (Demo)",
                "registration_number": "N-09.DEMO03",
                "layer": "NBFC-BL",
                "is_deposit_taking": False,
                "asset_size_cr": 1200.0,
                "products_offered": ["gold_loan", "agri_gold_loan"],
                "digital_lending_enabled": False,
                "uses_lending_service_providers": False,
                "customer_types": ["retail", "agriculture"],
                "geographies": ["south", "rural_tier_3_4"],
                "business_activities": ["branch_based_gold_lending"]
            },
            {
                "id": "nbfc-demo-04",
                "name": "Pragati Rural Deposit NBFC Ltd (Demo)",
                "registration_number": "A-12.DEMO04",
                "layer": "NBFC-ML",
                "is_deposit_taking": True,
                "asset_size_cr": 3400.0,
                "products_offered": ["vehicle_loan", "fixed_deposit", "small_business_loan"],
                "digital_lending_enabled": False,
                "uses_lending_service_providers": False,
                "customer_types": ["retail", "rural"],
                "geographies": ["north", "rural_tier_3_4"],
                "business_activities": ["public_deposit_acceptance", "commercial_vehicle_financing"]
            },
            {
                "id": "nbfc-demo-05",
                "name": "Incomplete Test Entity Ltd (Demo - Missing Fields)",
                "registration_number": "TEST-PENDING",
                "layer": None,
                "is_deposit_taking": None,
                "asset_size_cr": None,
                "products_offered": [],
                "digital_lending_enabled": None,
                "uses_lending_service_providers": None,
                "customer_types": [],
                "geographies": [],
                "business_activities": []
            }
        ]
        for c in companies_to_seed:
            ComplyrRepository.create_company(c)
        print(f"Seeded {len(companies_to_seed)} fictional NBFC profiles.")

    # 2. Seed Fictional Regulations
    existing_regulations = ComplyrRepository.get_regulations()
    if not existing_regulations:
        regulations_to_seed = [
            {
                "id": "REG-DEMO-DLG",
                "circular_number": "RBI/DEMO/2024/01",
                "title": "Fictional Demo Directive: Digital Lending & LSP Standards 2024",
                "issuing_authority": "Reserve Bank of India (Fictional Demo)",
                "department": "Department of Regulation",
                "publication_date": "2024-03-01",
                "effective_date": "2024-06-01",
                "summary": "Demonstration regulatory framework governing digital loan origination, third-party LSP oversight, direct account routing, and pre-disbursal disclosures.",
                "source_url": "https://www.rbi.org.in/demo/digital-lending",
                "is_demo_mode": True,
                "version": 1,
                "document_scope_criteria": {
                    "requires_digital_lending": True,
                    "target_layers": ["NBFC-BL", "NBFC-ML", "NBFC-UL", "NBFC-TL"]
                },
                "clauses": [
                    {
                        "clause_id": "REG-DEMO-DLG-C1",
                        "clause_number": "Clause 2.1",
                        "heading": "Direct Account-to-Account Disbursement Mandate",
                        "page_number": 3,
                        "text": "All loan disbursements and collections must be executed directly between the verified bank account of the borrower and the regulated NBFC, with no third-party pass-through pool accounts permitted.",
                        "criteria": {
                            "requires_digital_lending": True
                        },
                        "is_ambiguous": False,
                        "exceptions": [],
                        "obligations": ["Eliminate nodal accounts operated by LSPs", "Audit API payment flows"]
                    },
                    {
                        "clause_id": "REG-DEMO-DLG-C2",
                        "clause_number": "Clause 4.3",
                        "heading": "Lending Service Provider (LSP) Technical Due Diligence",
                        "page_number": 7,
                        "text": "Regulated entities engaging Lending Service Providers (LSPs) for customer acquisition or underwriting must conduct annual cybersecurity audits and enforce data privacy standards.",
                        "criteria": {
                            "requires_digital_lending": True,
                            "requires_lsp_usage": True
                        },
                        "is_ambiguous": False,
                        "exceptions": [],
                        "obligations": ["Conduct annual cybersecurity audits on all active LSPs"]
                    }
                ]
            },
            {
                "id": "REG-DEMO-SBR",
                "circular_number": "RBI/DEMO/2024/02",
                "title": "Fictional Demo Framework: Scale-Based Prudential Norms for Middle Layer 2024",
                "issuing_authority": "Reserve Bank of India (Fictional Demo)",
                "department": "Department of Supervision",
                "publication_date": "2024-01-15",
                "effective_date": "2024-04-01",
                "summary": "Demonstration prudential framework mandating independent Chief Compliance Officers and risk-based internal audits for Middle Layer and above NBFCs.",
                "source_url": "https://www.rbi.org.in/demo/sbr-middle-layer",
                "is_demo_mode": True,
                "version": 1,
                "document_scope_criteria": {
                    "target_layers": ["NBFC-ML", "NBFC-UL", "NBFC-TL"],
                    "min_asset_size_cr": 1000.0
                },
                "clauses": [
                    {
                        "clause_id": "REG-DEMO-SBR-C1",
                        "clause_number": "Clause 3.1",
                        "heading": "Chief Compliance Officer Appointment & Independence",
                        "page_number": 5,
                        "text": "Every NBFC classified in the Middle Layer or above with an asset size of ₹1,000 Crore and above shall designate an independent Chief Compliance Officer (CCO) with direct reporting lines to the Board.",
                        "criteria": {
                            "target_layers": ["NBFC-ML", "NBFC-UL", "NBFC-TL"],
                            "min_asset_size_cr": 1000.0
                        },
                        "is_ambiguous": False,
                        "exceptions": ["Base Layer NBFCs with asset size below ₹1,000 Crore are exempt"],
                        "obligations": ["Appoint CCO with minimum 3-year fixed tenure"]
                    }
                ]
            },
            {
                "id": "REG-DEMO-DEP",
                "circular_number": "RBI/DEMO/2024/03",
                "title": "Fictional Demo Directions: Public Deposit Reserves & Liquid Assets 2024",
                "issuing_authority": "Reserve Bank of India (Fictional Demo)",
                "department": "Department of Regulation",
                "publication_date": "2024-02-10",
                "effective_date": "2024-05-01",
                "summary": "Demonstration statutory directions requiring deposit-taking NBFCs (NBFC-D) to maintain statutory liquid asset buffers in approved securities.",
                "source_url": "https://www.rbi.org.in/demo/public-deposits",
                "is_demo_mode": True,
                "version": 1,
                "document_scope_criteria": {
                    "deposit_status": "DEPOSIT_TAKING_ONLY"
                },
                "clauses": [
                    {
                        "clause_id": "REG-DEMO-DEP-C1",
                        "clause_number": "Clause 1.2",
                        "heading": "Mandatory 15% Liquid Asset Buffer in Government Securities",
                        "page_number": 2,
                        "text": "Deposit-taking NBFCs shall maintain unencumbered approved securities of not less than 15% of outstanding public deposits as of the second preceding quarter.",
                        "criteria": {
                            "deposit_status": "DEPOSIT_TAKING_ONLY"
                        },
                        "is_ambiguous": False,
                        "exceptions": ["Non-deposit taking NBFCs are strictly exempt from this requirement"],
                        "obligations": ["Maintain daily liquid asset ledger in Treasury system"]
                    }
                ]
            },
            {
                "id": "REG-DEMO-AMB",
                "circular_number": "RBI/DEMO/2024/04",
                "title": "Fictional Demo Consultation: Provisional Capital Buffer on Unsecured Credit",
                "issuing_authority": "Reserve Bank of India (Fictional Demo)",
                "department": "Department of Regulation",
                "publication_date": "2024-05-01",
                "effective_date": "2024-09-01",
                "summary": "Draft consultation circular containing ambiguous thresholds and provisional risk weights on consumer loans requiring human review before implementation.",
                "source_url": "https://www.rbi.org.in/demo/draft-unsecured",
                "is_demo_mode": True,
                "version": 1,
                "document_scope_criteria": {
                    "relevant_products": ["personal_loan", "instant_credit"]
                },
                "clauses": [
                    {
                        "clause_id": "REG-DEMO-AMB-C1",
                        "clause_number": "Clause 5.1 (Provisional)",
                        "heading": "Additional Risk Weight Allocation on High Growth Portfolios",
                        "page_number": 8,
                        "text": "Entities with significant year-on-year growth in unsecured lending may be mandated to maintain an additional capital surcharge, subject to final regulatory determination.",
                        "criteria": {
                            "relevant_products": ["personal_loan", "instant_credit"]
                        },
                        "is_ambiguous": True,
                        "ambiguity_reason": "Term 'significant year-on-year growth' is not numerically defined in draft text.",
                        "exceptions": [],
                        "obligations": ["Model impact on Tier 1 CRAR under varying threshold scenarios"]
                    }
                ]
            },
            {
                "id": "REG-DEMO-EXC",
                "circular_number": "RBI/DEMO/2024/05",
                "title": "Fictional Demo Policy: Priority Sector Gold Backed Lending with Agriculture Exception",
                "issuing_authority": "Reserve Bank of India (Fictional Demo)",
                "department": "Financial Inclusion and Development Department",
                "publication_date": "2024-04-12",
                "effective_date": "2024-07-01",
                "summary": "Prudential policy mandating 75% LTV caps on commercial gold loans, while explicitly carving out agricultural gold credit from auction restrictions.",
                "source_url": "https://www.rbi.org.in/demo/gold-loans",
                "is_demo_mode": True,
                "version": 1,
                "document_scope_criteria": {
                    "relevant_products": ["gold_loan"]
                },
                "clauses": [
                    {
                        "clause_id": "REG-DEMO-EXC-C1",
                        "clause_number": "Clause 2.4",
                        "heading": "75% LTV Cap with Agricultural Gold Credit Carve-out",
                        "page_number": 4,
                        "text": "All loans backed by gold jewelry collateral shall be strictly capped at 75% Loan-to-Value (LTV). Provided that crop loans and agricultural gold advances shall be exempted from standard quarterly auction timelines.",
                        "criteria": {
                            "relevant_products": ["gold_loan"]
                        },
                        "is_ambiguous": False,
                        "exceptions": ["Agricultural crop loans and farmer gold advances are exempt from auction timelines"],
                        "obligations": ["Configure 75% LTV hard block in Gold Loan Management System"]
                    }
                ]
            }
        ]
        for r in regulations_to_seed:
            ComplyrRepository.create_regulation(r)
        print(f"Seeded {len(regulations_to_seed)} fictional regulatory scenarios.")

    # 3. Seed Baseline Demonstrative Assessments & Review Queue Items
    pending_reviews = ComplyrRepository.get_pending_reviews()
    if len(pending_reviews) == 0:
        from compli_core.decision_engine.engine import ApplicabilityDecisionEngine
        c_map = {c["id"]: c for c in ComplyrRepository.get_companies()}
        r_map = {r["id"]: r for r in ComplyrRepository.get_regulations()}

        # Needs Human Review (Ambiguous Regulatory Text: NovaFin + Unsecured Buffer)
        if "nbfc-demo-01" in c_map and "REG-DEMO-AMB" in r_map:
            res_amb = ApplicabilityDecisionEngine.evaluate(c_map["nbfc-demo-01"], r_map["REG-DEMO-AMB"])
            ComplyrRepository.save_assessment(res_amb)

        # Needs Human Review (Missing Profile Data: Incomplete Test Entity + Digital Lending)
        if "nbfc-demo-05" in c_map and "REG-DEMO-DLG" in r_map:
            res_missing = ApplicabilityDecisionEngine.evaluate(c_map["nbfc-demo-05"], r_map["REG-DEMO-DLG"])
            ComplyrRepository.save_assessment(res_missing)

        print("Seeded pending review queue items for demonstration.")


if __name__ == "__main__":
    seed_database()
