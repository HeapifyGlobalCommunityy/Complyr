"""
Tests for Traceability Pipeline & Mandatory Scenarios
Covers all 6 required test scenarios:
1. Regulation that clearly applies
2. Regulation that does not apply
3. Case where information is missing
4. Case that requires human review
5. Regulation that affects multiple business areas
6. Case where no supported impact can be identified
7. End-to-end traceability verification
"""

import sys
import os
import unittest
import tempfile
import shutil

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from compli_core.models.nbfc_profile import NBFCProfile
from compli_core.models.regulation import (
    RegulatoryDocument,
    RegulatoryClause,
    ApplicabilityCriteria
)
from compli_core.pipeline.traceability import TraceabilityPipeline


class TestTraceabilityPipeline(unittest.TestCase):

    def setUp(self):
        # Create a temp directory for test history
        self.test_dir = tempfile.mkdtemp()
        self.history_file = os.path.join(self.test_dir, "test_history.json")
        self.pipeline = TraceabilityPipeline(history_file_path=self.history_file)
        
        # Load sample data
        self.sample_nbfcs = {n.id: n for n in self.pipeline.load_sample_nbfcs()}
        self.sample_regs = {r.id: r for r in self.pipeline.load_sample_regulations()}

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_scenario_1_clearly_applies(self):
        """
        Scenario 1: Regulation that clearly applies.
        FintechPulse (Digital lending NBFC) + RBI Digital Lending Guidelines.
        """
        nbfc = self.sample_nbfcs["nbfc-001"]  # FintechPulse
        reg = self.sample_regs["RBI-2022-23-111"]  # Digital Lending
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=True)
        
        self.assertEqual(assessment.applicability.status.value, "APPLICABLE")
        self.assertEqual(assessment.applicability.confidence_level.value, "HIGH")
        self.assertGreater(len(assessment.applicability.applicable_clause_ids), 0)
        self.assertGreater(assessment.impact.total_impacts_count, 0)
        self.assertEqual(assessment.impact.overall_severity.value, "HIGH")

    def test_scenario_2_does_not_apply(self):
        """
        Scenario 2: Regulation that does NOT apply.
        Swarna Suraksha Gold Loans (Non-deposit) + Public Deposits Circular.
        """
        nbfc = self.sample_nbfcs["nbfc-003"]  # Gold Loan NBFC (Non-deposit)
        reg = self.sample_regs["RBI-2022-23-88"]   # Public Deposits Direction
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=True)
        
        self.assertEqual(assessment.applicability.status.value, "NOT_APPLICABLE")
        self.assertEqual(assessment.impact.total_impacts_count, 0)
        self.assertEqual(assessment.impact.overall_severity.value, "NONE")
        self.assertEqual(len(assessment.traceability_chain), 0)

    def test_scenario_3_missing_information(self):
        """
        Scenario 3: Case where information is missing.
        Incomplete Profile NBFC + Digital Lending Guidelines.
        """
        nbfc = self.sample_nbfcs["nbfc-005"]  # Incomplete Profile
        reg = self.sample_regs["RBI-2022-23-111"]
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=True)
        
        self.assertEqual(assessment.applicability.status.value, "NEEDS_HUMAN_REVIEW")
        self.assertTrue(assessment.applicability.human_review_required)
        self.assertGreater(len(assessment.applicability.missing_information_flags), 0)
        self.assertTrue(assessment.requires_human_attention)

    def test_scenario_4_requires_human_review_for_draft(self):
        """
        Scenario 4: Case that requires human review.
        Ambiguous draft consultation circular on unsecured lending.
        """
        nbfc = self.sample_nbfcs["nbfc-001"]
        reg = self.sample_regs["RBI-2024-25-AMBIGUOUS"]
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=True)
        
        self.assertEqual(assessment.applicability.status.value, "NEEDS_HUMAN_REVIEW")
        self.assertTrue(assessment.applicability.human_review_required)
        self.assertTrue(assessment.requires_human_attention)
        self.assertTrue(any("draft" in t.lower() for t in assessment.applicability.human_review_triggers))

    def test_scenario_5_affects_multiple_business_areas(self):
        """
        Scenario 5: Regulation that affects multiple business areas.
        RBI Digital Lending Guidelines affects Software, LSPs, Customer Journey, Policies, Internal Controls, and Reporting.
        """
        nbfc = self.sample_nbfcs["nbfc-001"]
        reg = self.sample_regs["RBI-2022-23-111"]
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=True)
        
        areas = list(assessment.impact.impacts_by_area.keys())
        # Should cover at least 4 distinct operational dimensions
        self.assertGreaterEqual(len(areas), 4)
        self.assertIn("SOFTWARE_SYSTEMS", areas)
        self.assertIn("VENDORS_AND_LSPS", areas)
        self.assertIn("CUSTOMER_JOURNEYS", areas)

    def test_scenario_6_no_supported_impact(self):
        """
        Scenario 6: Case where no supported impact can be identified.
        Apex Infra (strictly corporate/infra loans) assessed against Gold Loan Fair Practices Code.
        """
        nbfc = self.sample_nbfcs["nbfc-002"]  # Infra Finance
        reg = self.sample_regs["RBI-2024-25-19"]   # Gold Loan Circular
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=True)
        
        self.assertEqual(assessment.applicability.status.value, "NOT_APPLICABLE")
        self.assertEqual(assessment.impact.total_impacts_count, 0)
        # Traceability chain must NOT invent unsupported impacts
        self.assertEqual(len(assessment.traceability_chain), 0)

    def test_scenario_7_clause_to_business_traceability(self):
        """
        Scenario 7: Full clause-to-impact traceability verification.
        Every generated impact item in the traceability chain MUST possess:
        - Exact source clause ID and heading
        - Verbatim clause source text
        - Identified NBFC profile attribute
        - Concrete recommended actions
        """
        nbfc = self.sample_nbfcs["nbfc-001"]
        reg = self.sample_regs["RBI-2022-23-111"]
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=True)
        
        self.assertGreater(len(assessment.traceability_chain), 0)
        for link in assessment.traceability_chain:
            self.assertTrue(link.clause_id.startswith("DLG-2022"))
            self.assertGreater(len(link.clause_source_text), 15)
            self.assertGreater(len(link.clause_heading), 3)
            self.assertGreater(len(link.recommended_actions), 0)
            self.assertIn(link.severity, ["HIGH", "MEDIUM", "LOW"])


if __name__ == "__main__":
    unittest.main()
