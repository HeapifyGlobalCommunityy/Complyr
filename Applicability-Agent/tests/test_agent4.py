"""
Tests for Agent 4: Impact Agent
Validates:
- Multi-area business impact identification
- Correct zero-impact when Agent 3 returns NOT_APPLICABLE
- Severity evaluation and practical remediation action generation
- Flagging uncertain impacts for human review
"""

import sys
import os
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from compli_core.models.nbfc_profile import NBFCProfile
from compli_core.models.regulation import (
    RegulatoryDocument,
    RegulatoryClause,
    ApplicabilityCriteria
)
from compli_core.models.applicability import (
    ApplicabilityResult,
    ApplicabilityStatus,
    ConfidenceLevel,
    ClauseEvidence
)
from compli_core.models.impact import ImpactSeverity, BusinessArea
from compli_core.agent4_impact.engine import ImpactAgent


class TestAgent4Impact(unittest.TestCase):

    def setUp(self):
        self.agent = ImpactAgent()
        
        self.nbfc = NBFCProfile(
            id="test-nbfc-digital",
            name="FintechPulse Lending Solutions Ltd",
            layer="NBFC-BL",
            is_deposit_taking=False,
            asset_size_cr=450.0,
            products_offered=["personal_loan", "instant_credit"],
            digital_lending_enabled=True,
            uses_lending_service_providers=True,
            metadata={"active_lsp_partners": ["LoanConnect Pvt Ltd"]}
        )

        self.regulation = RegulatoryDocument(
            id="RBI-DLG-2022",
            circular_number="RBI/2022-23/111",
            title="Guidelines on Digital Lending",
            issue_date="2022-09-02",
            effective_date="2022-11-30",
            summary="Digital lending rules",
            clauses=[
                RegulatoryClause(
                    clause_id="C-3.1",
                    clause_number="Clause 3.1",
                    heading="Disbursement Routing",
                    text="Disbursements directly to borrower account without LSP pool account.",
                    affected_business_areas=["SOFTWARE_SYSTEMS", "VENDORS_AND_LSPS", "INTERNAL_CONTROLS"],
                    default_severity="HIGH",
                    recommended_action_templates=["Audit payment gateway flows"]
                ),
                RegulatoryClause(
                    clause_id="C-4.1",
                    clause_number="Clause 4.1",
                    heading="Key Fact Statement",
                    text="Provide standardized KFS detailing APR and cooling-off period.",
                    affected_business_areas=["CUSTOMER_JOURNEYS", "POLICIES"],
                    default_severity="HIGH",
                    recommended_action_templates=["Configure mobile app KFS screen"]
                )
            ]
        )

    def test_agent4_multi_area_impact(self):
        """
        Test Case 1: When regulation applies, multiple business areas are identified
        with high severity, specific actions, and source clause links.
        """
        app_result = ApplicabilityResult(
            assessment_id="APP-001",
            nbfc_id=self.nbfc.id,
            nbfc_name=self.nbfc.name,
            regulation_id=self.regulation.id,
            regulation_title=self.regulation.title,
            circular_number=self.regulation.circular_number,
            status=ApplicabilityStatus.APPLICABLE,
            confidence_score=0.95,
            confidence_level=ConfidenceLevel.HIGH,
            primary_reason="Digital lending regulation applies to digital NBFC",
            applicable_clause_ids=["C-3.1", "C-4.1"],
            supporting_clauses=[
                ClauseEvidence(
                    clause_id="C-3.1",
                    clause_number="Clause 3.1",
                    heading="Disbursement Routing",
                    text_snippet="Disbursements directly...",
                    why_matched="Entity operates digital lending"
                )
            ],
            assessed_at="2024-01-01T00:00:00Z"
        )

        impact_result = self.agent.assess_impact(
            applicability=app_result,
            regulation=self.regulation,
            nbfc=self.nbfc
        )

        self.assertEqual(impact_result.overall_severity, ImpactSeverity.HIGH)
        # 3 areas from C-3.1 + 2 areas from C-4.1 = 5 discrete impacts
        self.assertEqual(impact_result.total_impacts_count, 5)
        
        # Verify affected areas exist
        self.assertIn("SOFTWARE_SYSTEMS", impact_result.impacts_by_area)
        self.assertIn("VENDORS_AND_LSPS", impact_result.impacts_by_area)
        self.assertIn("INTERNAL_CONTROLS", impact_result.impacts_by_area)
        self.assertIn("CUSTOMER_JOURNEYS", impact_result.impacts_by_area)
        self.assertIn("POLICIES", impact_result.impacts_by_area)

        # Check traceability back to clause
        for imp in impact_result.impacts:
            self.assertTrue(imp.supporting_clause_id in ["C-3.1", "C-4.1"])
            self.assertGreater(len(imp.recommended_actions), 0)
            self.assertGreater(len(imp.explanation), 20)

    def test_agent4_not_applicable_yields_zero_impact(self):
        """
        Test Case 2: When Agent 3 says NOT_APPLICABLE, Agent 4 does NOT invent impacts.
        """
        app_result = ApplicabilityResult(
            assessment_id="APP-002",
            nbfc_id=self.nbfc.id,
            nbfc_name=self.nbfc.name,
            regulation_id=self.regulation.id,
            regulation_title=self.regulation.title,
            circular_number=self.regulation.circular_number,
            status=ApplicabilityStatus.NOT_APPLICABLE,
            confidence_score=0.95,
            confidence_level=ConfidenceLevel.HIGH,
            primary_reason="Entity is out of scope",
            applicable_clause_ids=[],
            supporting_clauses=[],
            assessed_at="2024-01-01T00:00:00Z"
        )

        impact_result = self.agent.assess_impact(
            applicability=app_result,
            regulation=self.regulation,
            nbfc=self.nbfc
        )

        self.assertEqual(impact_result.overall_severity, ImpactSeverity.NONE)
        self.assertEqual(impact_result.total_impacts_count, 0)
        self.assertEqual(len(impact_result.impacts), 0)
        self.assertIn("Zero operational impact", impact_result.executive_summary)

    def test_agent4_human_review_flag_propagation(self):
        """
        Test Case 3: When Agent 3 status is NEEDS_HUMAN_REVIEW,
        Agent 4 propagates human_review_required flag and marks impacts provisional.
        """
        app_result = ApplicabilityResult(
            assessment_id="APP-003",
            nbfc_id=self.nbfc.id,
            nbfc_name=self.nbfc.name,
            regulation_id=self.regulation.id,
            regulation_title=self.regulation.title,
            circular_number=self.regulation.circular_number,
            status=ApplicabilityStatus.NEEDS_HUMAN_REVIEW,
            confidence_score=0.45,
            confidence_level=ConfidenceLevel.LOW,
            primary_reason="Missing fields require review",
            applicable_clause_ids=["C-3.1"],
            supporting_clauses=[],
            human_review_required=True,
            human_review_triggers=["Missing vendor contracts"],
            assessed_at="2024-01-01T00:00:00Z"
        )

        impact_result = self.agent.assess_impact(
            applicability=app_result,
            regulation=self.regulation,
            nbfc=self.nbfc
        )

        self.assertTrue(impact_result.human_review_required)
        self.assertGreater(len(impact_result.human_review_items), 0)
        for imp in impact_result.impacts:
            self.assertTrue(imp.human_review_required)
            self.assertIn("provisional", imp.human_review_notes.lower())


if __name__ == "__main__":
    unittest.main()
