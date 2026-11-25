"""
Complyr Applicability Assessment Comprehensive Test Suite
Covers all 10 mandatory test scenarios defined in Section 13:
1. A regulation that clearly applies.
2. A regulation that clearly does not apply.
3. A case with missing company information.
4. A regulation with multiple applicability conditions.
5. A regulation containing an exception.
6. An ambiguous regulatory clause.
7. A company with unknown LSP status.
8. Two companies assessed against the same regulation.
9. A company profile updated after an earlier assessment.
10. A new version of a regulatory document.
"""

import sys
import os
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from compli_core.db.database import init_database
from compli_core.db.repository import ComplyrRepository
from compli_core.db.seed_data import seed_database
from compli_core.decision_engine.engine import ApplicabilityDecisionEngine


class TestRegulatoryApplicabilityAssessment(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        init_database()
        seed_database()

    def setUp(self):
        self.companies = {c["id"]: c for c in ComplyrRepository.get_companies()}
        self.regulations = {r["id"]: r for r in ComplyrRepository.get_regulations()}

    def test_case_1_clearly_applies(self):
        """1. A regulation that clearly applies: NovaFin (Digital Lending NBFC) + Digital Lending Directive."""
        company = self.companies["nbfc-demo-01"]
        reg = self.regulations["REG-DEMO-DLG"]
        
        result = ApplicabilityDecisionEngine.evaluate(company, reg)
        
        self.assertEqual(result["status"], "APPLICABLE")
        self.assertEqual(result["confidence_level"], "HIGH")
        self.assertGreater(len(result["supporting_clauses"]), 0)
        self.assertFalse(result["human_review_required"])
        self.assertIn("Clause 2.1", [c["clause_number"] for c in result["supporting_clauses"]])

    def test_case_2_clearly_does_not_apply(self):
        """2. A regulation that clearly does not apply: Swarna Suraksha (Non-Deposit) + Public Deposit Reserves."""
        company = self.companies["nbfc-demo-03"]
        reg = self.regulations["REG-DEMO-DEP"]
        
        result = ApplicabilityDecisionEngine.evaluate(company, reg)
        
        self.assertEqual(result["status"], "NOT_APPLICABLE")
        self.assertEqual(result["confidence_level"], "HIGH")
        self.assertEqual(len(result["supporting_clauses"]), 0)
        self.assertFalse(result["human_review_required"])
        self.assertTrue(any("non-deposit" in s.lower() for s in result["conditions_not_satisfied"]))

    def test_case_3_missing_company_information(self):
        """3. A case with missing company information: Incomplete Test Entity + Digital Lending Directive."""
        company = self.companies["nbfc-demo-05"]
        reg = self.regulations["REG-DEMO-DLG"]
        
        result = ApplicabilityDecisionEngine.evaluate(company, reg)
        
        self.assertEqual(result["status"], "NEEDS_HUMAN_REVIEW")
        self.assertEqual(result["confidence_level"], "LOW")
        self.assertTrue(result["human_review_required"])
        self.assertGreater(len(result["missing_information"]), 0)

    def test_case_4_multiple_applicability_conditions(self):
        """4. A regulation with multiple applicability conditions: requires BOTH digital lending AND LSP usage."""
        company = self.companies["nbfc-demo-01"]  # Has both digital_lending=True and uses_lsp=True
        reg = self.regulations["REG-DEMO-DLG"]
        
        result = ApplicabilityDecisionEngine.evaluate(company, reg)
        
        # Clause 4.3 specifically requires both
        clause_4_3 = next((c for c in result["supporting_clauses"] if c["clause_number"] == "Clause 4.3"), None)
        self.assertIsNotNone(clause_4_3)
        self.assertEqual(result["status"], "APPLICABLE")

    def test_case_5_regulation_containing_exception(self):
        """5. A regulation containing an exception: Gold loan regulation with agricultural carve-out."""
        company = self.companies["nbfc-demo-03"]  # Offers gold_loan and agri_gold_loan
        reg = self.regulations["REG-DEMO-EXC"]
        
        result = ApplicabilityDecisionEngine.evaluate(company, reg)
        
        self.assertEqual(result["status"], "APPLICABLE")
        self.assertGreater(len(result["exceptions_considered"]), 0)
        self.assertTrue(any("exempt" in e.lower() for e in result["exceptions_considered"]))

    def test_case_6_ambiguous_regulatory_clause(self):
        """6. An ambiguous regulatory clause: Consultation paper with undefined thresholds."""
        company = self.companies["nbfc-demo-01"]
        reg = self.regulations["REG-DEMO-AMB"]
        
        result = ApplicabilityDecisionEngine.evaluate(company, reg)
        
        self.assertEqual(result["status"], "NEEDS_HUMAN_REVIEW")
        self.assertTrue(result["human_review_required"])
        self.assertIn("ambiguity", result["short_summary"].lower())

    def test_case_7_unknown_lsp_status(self):
        """7. A company with unknown LSP status: uses_lending_service_providers is None."""
        # Create entity with unknown LSP status
        company = dict(self.companies["nbfc-demo-01"])
        company["uses_lending_service_providers"] = None
        reg = self.regulations["REG-DEMO-DLG"]
        
        result = ApplicabilityDecisionEngine.evaluate(company, reg)
        
        # Must trigger NEEDS_HUMAN_REVIEW because Clause 4.3 depends on LSP usage
        self.assertEqual(result["status"], "NEEDS_HUMAN_REVIEW")
        self.assertTrue(result["human_review_required"])
        self.assertTrue(any("lending service provider" in m.lower() for m in result["missing_information"]))

    def test_case_8_two_companies_assessed_against_same_regulation(self):
        """8. Two companies assessed against the same regulation: NovaFin vs Heritage Infra on Middle Layer SBR."""
        reg = self.regulations["REG-DEMO-SBR"]
        
        # NovaFin is Base Layer (under 1000 Cr) -> NOT APPLICABLE
        res_novafin = ApplicabilityDecisionEngine.evaluate(self.companies["nbfc-demo-01"], reg)
        self.assertEqual(res_novafin["status"], "NOT_APPLICABLE")
        
        # Heritage Infra is Middle Layer (6500 Cr) -> APPLICABLE
        res_heritage = ApplicabilityDecisionEngine.evaluate(self.companies["nbfc-demo-02"], reg)
        self.assertEqual(res_heritage["status"], "APPLICABLE")
        self.assertIn("Clause 3.1", [c["clause_number"] for c in res_heritage["supporting_clauses"]])

    def test_case_9_company_profile_updated_after_earlier_assessment(self):
        """9. A company profile updated after an earlier assessment: version increments, past assessment preserved."""
        # 1. Run initial assessment on Pragati Rural Deposit NBFC
        company = self.companies["nbfc-demo-04"]
        reg = self.regulations["REG-DEMO-DEP"]
        initial_version = company["version"]
        
        res_initial = ApplicabilityDecisionEngine.evaluate(company, reg)
        saved_initial = ComplyrRepository.save_assessment(res_initial)
        
        self.assertEqual(saved_initial["company_version"], initial_version)
        
        # 2. Update company profile (e.g. increase asset size or surrender deposit status)
        updated = dict(company)
        updated["asset_size_cr"] = (company.get("asset_size_cr") or 3000.0) + 500.0
        new_company_profile = ComplyrRepository.update_company(company["id"], updated)
        
        self.assertEqual(new_company_profile["version"], initial_version + 1)
        
        # 3. Previous assessment still references initial version
        retrieved_initial = ComplyrRepository.get_assessment(saved_initial["assessment_id"])
        self.assertEqual(retrieved_initial["company_version"], initial_version)
        
        # 4. Re-run assessment with new profile version
        res_v2 = ApplicabilityDecisionEngine.evaluate(new_company_profile, reg)
        saved_v2 = ComplyrRepository.save_assessment(res_v2)
        
        self.assertEqual(saved_v2["company_version"], initial_version + 1)
        self.assertNotEqual(saved_initial["assessment_id"], saved_v2["assessment_id"])

    def test_case_10_new_version_of_regulatory_document(self):
        """10. A new version of a regulatory document: reassessment tracks regulation version."""
        company = self.companies["nbfc-demo-01"]
        reg = self.regulations["REG-DEMO-DLG"]
        initial_reg_version = reg["version"]
        
        # Assessment on Initial Version
        res_v1 = ApplicabilityDecisionEngine.evaluate(company, reg)
        saved_v1 = ComplyrRepository.save_assessment(res_v1)
        self.assertEqual(saved_v1["regulation_version"], initial_reg_version)
        
        # Increment Regulation to next version
        new_reg_version = initial_reg_version + 1
        updated_reg = ComplyrRepository.update_regulation_version(reg["id"], new_version=new_reg_version)
        self.assertEqual(updated_reg["version"], new_reg_version)
        
        # Re-assessment on New Version
        res_v2 = ApplicabilityDecisionEngine.evaluate(company, updated_reg)
        saved_v2 = ComplyrRepository.save_assessment(res_v2)
        self.assertEqual(saved_v2["regulation_version"], new_reg_version)
        
        # Verify previous assessment retains initial version
        check_v1 = ComplyrRepository.get_assessment(saved_v1["assessment_id"])
        self.assertEqual(check_v1["regulation_version"], initial_reg_version)


if __name__ == "__main__":
    unittest.main()
