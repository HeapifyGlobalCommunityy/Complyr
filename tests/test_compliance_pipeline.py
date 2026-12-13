import asyncio
from datetime import date

from compliance.assessment_generator import LocalRuleAssessmentGenerator
from compliance.models import AssessmentStatus, ComplianceCheckRequest
from compliance.service import ComplianceService
from regulatory.models import (
    AuditEvent,
    Obligation,
    Regulation,
    RegulationClause,
    RegulationType,
    SourceSpan,
)
from regulatory.repositories import InMemoryAssessmentRepo, InMemoryAuditRepo, InMemoryProfileRepo, InMemoryRegulationRepo
from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.ports import Clause, Document


class Corpus:
    async def get_document(self, document_id):
        if document_id == "rbi:doc1-v1":
            return Document(document_id, "active", date(2025, 1, 1))
        return None

    async def get_clause(self, document_id, clause_id):
        if document_id == "rbi:doc1-v1" and clause_id == "7":
            return Clause("7", document_id, "Section 1. The NBFC shall retain customer records.", 2)
        return None


class Graph:
    async def entity_exists(self, tenant_id, entity_type, entity_id):
        return False


class TestVerifierLLM:
    model_name = "test-verifier"

    async def complete_json(self, system, user):
        if "split a compliance answer" in system:
            return {"claims": [{
                "text": "The NBFC shall retain customer records.",
                "kind": "regulatory", "document_id": "rbi:doc1-v1", "clause_id": "7",
            }]}
        if "decide if the SOURCE alone supports the claim" in system:
            return {"status": "supported", "reason": "Test fixture source supports claim"}
        return {}


def test_local_assessment_uses_stored_obligations_and_verifier():
    repo = InMemoryRegulationRepo()
    regulation = Regulation(
        id="rbi:doc1-v1", title="Sample circular", document_type=RegulationType.circular,
        source="offline fixture", content_hash="b" * 64, version=1,
        publication_date=date(2025, 1, 1),
    )
    repo.save_regulation("tenant-a", regulation)
    clause_text = "Section 1. The NBFC shall retain customer records."
    obligation_text = "The NBFC shall retain customer records."
    obligation_start = 40 + clause_text.index(obligation_text)
    span = SourceSpan(page=2, char_start=obligation_start,
                      char_end=obligation_start + len(obligation_text))
    obligation = Obligation(
        id="obl-1", regulation_id=regulation.id, clause_id="7",
        text=obligation_text, source_span=span,
        products=["personal_loan_dla"], journeys=["onboarding"],
        data_elements=["aadhaar"], customer_types=["retail"], nbfc_layers=["middle_layer"],
        scope_confirmed=True,
    )
    repo.save_obligation("tenant-a", obligation)
    clause = RegulationClause(id="7", regulation_id=regulation.id,
                              text=clause_text,
                              source_span=SourceSpan(page=2, char_start=40, char_end=40 + len(clause_text)),
                              obligations=[obligation])
    repo.save_clause("tenant-a", clause)

    def verifier_factory(tenant_id):
        return VerifierAgent(Corpus(), Graph(), TestVerifierLLM())

    assessments = InMemoryAssessmentRepo()
    audits = InMemoryAuditRepo()
    profiles = InMemoryProfileRepo()
    service = ComplianceService(LocalRuleAssessmentGenerator(repo), verifier_factory,
                                assessments, audits, profiles)
    request = ComplianceCheckRequest(
        product="personal_loan_dla", journey="onboarding", customer_type="retail",
        data_elements=["aadhaar"], nbfc_layer="middle_layer",
    )
    result = asyncio.run(service.check("tenant-a", request))
    assert result.status == AssessmentStatus.at_risk
    assert result.verification.verdict == "verified"
    assert result.verification.citation_coverage == 1.0
    assert result.evidence_status.value == "MISSING"
    assert result.impacted_obligations[0].citations == ["rbi:doc1-v1#7"]
    assert len(result.request_sha256) == 64
    assert assessments.get("tenant-a", result.check_id) is not None
    assert assessments.get("tenant-b", result.check_id) is None
    assert any(event.event_type == "compliance.check.completed" for event in audits.list_events("tenant-a"))
