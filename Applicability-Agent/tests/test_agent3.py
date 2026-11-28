"""
Tests for Agent 3: Applicability Agent
Validates:
- Regulation that clearly applies
- Regulation that does not apply
- Missing information triggering NEEDS_HUMAN_REVIEW
- Exemption/out-of-scope layers
"""

import sys
import os
import unittest

# Ensure compli_core can be imported from root directory
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from compli_core.models.nbfc_profile import NBFCProfile
from compli_core.models.regulation import (
    RegulatoryDocument,
    RegulatoryClause,
    ApplicabilityCriteria
)
from compli_core.models.applicability import ApplicabilityStatus, ConfidenceLevel
from compli_core.agent3_applicability.engine import ApplicabilityAgent


class TestAgent3Applicability(unittest.TestCase):

    def setUp(self):
        self.agent = ApplicabilityAgent()

    def test_agent3_clearly_applies(self):
        """
        Test Case 1: Regulation that clearly applies.
        Digital lending regulation applied to a digital NBFC that uses LSPs.
        """
        nbfc = NBFCProfile(
            id="test-nbfc-1",
            name="Digital QuickPay Finance Ltd",
            layer="NBFC-BL",
            is_deposit_taking=False,
            asset_size_cr=300.0,
            products_offered=["personal_loan"],
            digital_lending_enabled=True,
            uses_lending_service_providers=True
        )
        
        regulation = RegulatoryDocument(
            id="TEST-REG-01",
            circular_number="TEST/2024/01",
            title="Test Digital Lending Directives",
            issue_date="2024-01-01",
            effective_date="2024-02-01",
            summary="Mandatory rules for all entities doing digital lending",
            document_scope_criteria=ApplicabilityCriteria(
                requires_digital_lending=True
            ),
            clauses=[
                RegulatoryClause(
                    clause_id="C-1",
                    clause_number="Clause 1",
                    heading="Direct Disbursement",
                    text="Disbursements must go directly to borrower bank account.",
                    criteria=ApplicabilityCriteria(requires_digital_lending=True),
                    affected_business_areas=["SOFTWARE_SYSTEMS"]
                )
            ]
        )
        
        result = self.agent.assess_applicability(nbfc, regulation)
        
        self.assertEqual(result.status, ApplicabilityStatus.APPLICABLE)
        self.assertEqual(result.confidence_level, ConfidenceLevel.HIGH)
        self.assertEqual(len(result.applicable_clause_ids), 1)
        self.assertIn("C-1", result.applicable_clause_ids)
        self.assertEqual(len(result.supporting_clauses), 1)
        self.assertEqual(result.supporting_clauses[0].clause_id, "C-1")
        self.assertFalse(result.human_review_required)

    def test_agent3_does_not_apply(self):
        """
        Test Case 2: Regulation that does NOT apply.
        Public deposit directions tested against a Non-Deposit taking NBFC.
        """
        nbfc = NBFCProfile(
            id="test-nbfc-2",
            name="Strictly Non-Deposit Lending Ltd",
            layer="NBFC-BL",
            is_deposit_taking=False,
            asset_size_cr=400.0
        )
        
        regulation = RegulatoryDocument(
            id="TEST-REG-02",
            circular_number="TEST/2024/02",
            title="Public Deposit Reserves Regulation",
            issue_date="2024-01-01",
            effective_date="2024-02-01",
            summary="Only for deposit-taking institutions",
            document_scope_criteria=ApplicabilityCriteria(
                deposit_status="DEPOSIT_TAKING_ONLY"
            ),
            clauses=[]
        )
        
        result = self.agent.assess_applicability(nbfc, regulation)
        
        self.assertEqual(result.status, ApplicabilityStatus.NOT_APPLICABLE)
        self.assertGreaterEqual(result.confidence_score, 0.90)
        self.assertEqual(len(result.applicable_clause_ids), 0)
        self.assertTrue(any("Non-deposit taking" in r for r in result.detailed_reasons))

    def test_agent3_missing_information_triggers_human_review(self):
        """
        Test Case 3: Missing information triggers NEEDS_HUMAN_REVIEW.
        NBFC has None for digital_lending_enabled when regulation mandates it.
        """
        nbfc = NBFCProfile(
            id="test-nbfc-3",
            name="Unknown Operations Finance",
            layer="NBFC-BL",
            is_deposit_taking=False,
            asset_size_cr=200.0,
            digital_lending_enabled=None  # Missing!
        )
        
        regulation = RegulatoryDocument(
            id="TEST-REG-03",
            circular_number="TEST/2024/03",
            title="Digital Operations Audit",
            issue_date="2024-01-01",
            effective_date="2024-02-01",
            summary="Digital lending verification",
            document_scope_criteria=ApplicabilityCriteria(
                requires_digital_lending=True
            ),
            clauses=[]
        )
        
        result = self.agent.assess_applicability(nbfc, regulation)
        
        self.assertEqual(result.status, ApplicabilityStatus.NEEDS_HUMAN_REVIEW)
        self.assertTrue(result.human_review_required)
        self.assertGreater(len(result.missing_information_flags), 0)
        self.assertTrue(any("digital_lending" in flag.lower() for flag in result.missing_information_flags))

    def test_agent3_out_of_scope_layer(self):
        """
        Test Case 4: Regulation targets Middle/Upper Layer, NBFC is Base Layer.
        """
        nbfc = NBFCProfile(
            id="test-nbfc-4",
            name="Small Scale Base Layer Ltd",
            layer="NBFC-BL",
            is_deposit_taking=False,
            asset_size_cr=150.0
        )
        
        regulation = RegulatoryDocument(
            id="TEST-REG-04",
            circular_number="TEST/2024/04",
            title="Scale Based Regulation Middle Layer Norms",
            issue_date="2024-01-01",
            effective_date="2024-02-01",
            summary="Applies only to Middle Layer and above",
            document_scope_criteria=ApplicabilityCriteria(
                target_layers=["NBFC-ML", "NBFC-UL", "NBFC-TL"],
                min_asset_size_cr=1000.0
            ),
            clauses=[]
        )
        
        result = self.agent.assess_applicability(nbfc, regulation)
        
        self.assertEqual(result.status, ApplicabilityStatus.NOT_APPLICABLE)
        self.assertTrue(any("NBFC-BL" in r for r in result.detailed_reasons))


if __name__ == "__main__":
    unittest.main()
