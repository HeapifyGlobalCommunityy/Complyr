"""
Tests for Compliance Verification, Remediation Centre, and Review Queue
"""

import sys
import os
import unittest
import tempfile
import shutil

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from compli_core.models.nbfc_profile import NBFCProfile
from compli_core.models.regulation import RegulatoryDocument, RegulatoryClause, ApplicabilityCriteria
from compli_core.pipeline.traceability import TraceabilityPipeline
from compli_core.models.verification import VerificationStatus
from compli_core.models.remediation import RemediationPriority, RemediationStatus


class TestPlatformModules(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.history_file = os.path.join(self.test_dir, "test_hist.json")
        self.rem_file = os.path.join(self.test_dir, "test_rem.json")
        self.rev_file = os.path.join(self.test_dir, "test_rev.json")
        
        self.pipeline = TraceabilityPipeline(
            history_file_path=self.history_file,
            data_dir=os.path.join(os.path.dirname(__file__), "..", "compli_core", "data")
        )
        self.pipeline.remediation_engine.data_file_path = self.rem_file
        self.pipeline.review_engine.data_file_path = self.rev_file

        self.sample_nbfcs = {n.id: n for n in self.pipeline.load_sample_nbfcs()}
        self.sample_regs = {r.id: r for r in self.pipeline.load_sample_regulations()}

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_compliance_verification_clean_run(self):
        """Test verification passes with high score for fully complete assessment."""
        nbfc = self.sample_nbfcs["nbfc-001"]
        reg = self.sample_regs["RBI-2022-23-111"]
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=False)
        
        self.assertIsNotNone(assessment.verification)
        self.assertGreaterEqual(assessment.verification.verification_score, 0.8)
        self.assertEqual(assessment.verification.status, VerificationStatus.VERIFIED)
        self.assertEqual(assessment.verification.failed_checks, 0)

    def test_compliance_verification_flags_missing_data(self):
        """Test verification flags incomplete NBFC profile."""
        nbfc = self.sample_nbfcs["nbfc-005"]  # Incomplete profile
        reg = self.sample_regs["RBI-2022-23-111"]
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=False)
        
        self.assertIsNotNone(assessment.verification)
        self.assertIn("Entity Attribute Sufficiency", [c.check_name for c in assessment.verification.checks if not c.passed])
        self.assertGreater(len(assessment.verification.missing_evidence_items), 0)

    def test_remediation_task_generation(self):
        """Test remediation tasks are generated for applicable regulations with departments and due dates."""
        nbfc = self.sample_nbfcs["nbfc-001"]
        reg = self.sample_regs["RBI-2022-23-111"]
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=False)
        
        self.assertGreater(len(assessment.remediation_tasks), 0)
        for task in assessment.remediation_tasks:
            self.assertIn(task.priority, [RemediationPriority.CRITICAL, RemediationPriority.HIGH, RemediationPriority.MEDIUM])
            self.assertIsNotNone(task.department)
            self.assertIsNotNone(task.due_date)
            self.assertEqual(task.status, RemediationStatus.OPEN)

    def test_human_review_queue_enqueuing(self):
        """Test human review queue captures uncertain assessments."""
        nbfc = self.sample_nbfcs["nbfc-001"]
        reg = self.sample_regs["RBI-2024-25-AMBIGUOUS"]  # Draft circular
        
        assessment = self.pipeline.run_assessment(nbfc, reg, save_history=False)
        
        self.assertIsNotNone(assessment.review_item)
        self.assertEqual(assessment.review_item.status.value, "PENDING")
        self.assertIn("Draft", assessment.review_item.trigger_reason)


if __name__ == "__main__":
    unittest.main()
