"""Confidence must flow through unchanged: a low score is never raised to pass the 0.80 gate."""
import pytest

from orchestration.adapters import RemediationAdapter
from orchestration.service import OrchestrationService
from tests.test_orchestration import event, profile, regulation  # shared fixtures

IMPACT = {
    "regulation_title": "Digital Lending Directions",
    "impacts": [{
        "impact_id": "IMP-1", "business_area": "VENDORS_AND_LSPS", "severity": "HIGH",
        "explanation": "LSP due diligence evidence is missing.",
        "supporting_clause_id": "DL-7.2",
        "supporting_clause_text": "The regulated entity shall maintain evidence of LSP due diligence.",
    }],
}


def _plan(confidence):
    return RemediationAdapter().invoke(IMPACT, profile(), event(), confidence=confidence)


def test_low_confidence_blocks_the_plan():
    plan = _plan(0.65)
    assert plan["review_status"] == "BLOCKED_LOW_CONFIDENCE"
    assert plan["assigned_reviewers"] == []


def test_high_confidence_routes_to_executive_quorum():
    plan = _plan(0.95)
    assert plan["review_status"] == "PENDING_APPROVAL"
    assert set(plan["assigned_reviewers"]) == {"CHIEF_RISK_OFFICER", "GENERAL_COUNSEL", "HEAD_OF_COMPLIANCE"}


def test_assessment_graph_passes_applicability_confidence_to_remediation(tmp_path, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    seen = []
    real_invoke = RemediationAdapter.invoke

    def spy(self, impact, profile_, event_, *, confidence, feedback=None):
        seen.append(confidence)
        return real_invoke(self, impact, profile_, event_, confidence=confidence, feedback=feedback)

    monkeypatch.setattr(RemediationAdapter, "invoke", spy)
    service = OrchestrationService(tmp_path)
    paused = service.start_assessment("tenant-a", event(), profile(), regulation())
    state = service.resume(paused["workflow_id"], {"decision": "APPROVED", "reviewer_id": "u1",
                           "reviewer_role": "Compliance", "authenticated": True}, "tenant-a")
    service.close()

    assert "remediation" in state
    assert seen == [pytest.approx(state["applicability"]["confidence_score"])]
