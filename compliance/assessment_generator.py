from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from compliance.applicability import select_applicable_obligations
from compliance.models import ComplianceCheckRequest, ImpactedObligation
from regulatory.models import Obligation
from regulatory.repositories import InMemoryRegulationRepo
from verifier_agent.verifier.schemas import Citation as VerifierCitation


@dataclass
class AssessmentDraft:
    impacts: list[ImpactedObligation]
    citations: list[VerifierCitation]
    regulatory_text: list[dict]
    controls: list[str]
    claim_text: str
    selected_obligations: list[Obligation]


class AssessmentGenerator(ABC):
    @abstractmethod
    def generate(self, tenant_id: str, request: ComplianceCheckRequest) -> AssessmentDraft:
        raise NotImplementedError

    @abstractmethod
    def regenerate(self, request: ComplianceCheckRequest, failed_checks: list[str]) -> AssessmentDraft:
        raise NotImplementedError


class LocalRuleAssessmentGenerator(AssessmentGenerator):
    """Builds drafts only from exact, stored obligations; it does not invent RBI rules."""

    def __init__(self, regulations: InMemoryRegulationRepo):
        self.regulations = regulations

    def generate(self, tenant_id: str, request: ComplianceCheckRequest) -> AssessmentDraft:
        regs = self.regulations.list_regulations(tenant_id)
        active = {item.id for item in regs if item.status.value == "active"}
        obligation_map = {item.id: item for item in regs}
        obligations = self.regulations.list_all_obligations(tenant_id)
        selected = select_applicable_obligations(obligations, request, active)
        impacts = []
        citations = []
        source_text = []
        controls = set()
        for obligation in selected:
            regulation = obligation_map[obligation.regulation_id]
            clause_list = self.regulations.list_clauses(tenant_id, regulation.id) or []
            clause = next((item for item in clause_list if item.id == obligation.clause_id), None)
            if clause is None or clause.source_span.page != obligation.source_span.page:
                continue
            relative_start = obligation.source_span.char_start - clause.source_span.char_start
            relative_end = obligation.source_span.char_end - clause.source_span.char_start
            if (relative_start < 0 or relative_end > len(clause.text)
                    or clause.text[relative_start:relative_end] != obligation.text):
                continue
            reference = f"{regulation.id}#{obligation.clause_id}"
            citation = VerifierCitation(document_id=regulation.id, clause_id=obligation.clause_id,
                                        quote=obligation.text, page=obligation.source_span.page,
                                        effective_date=regulation.publication_date)
            citations.append(citation)
            source_text.append(obligation.text)
            impacts.append(ImpactedObligation(
                source=regulation.title,
                clause=clause.id,
                issue="Review whether this stored obligation is addressed in the supplied journey and evidence.",
                required_action=obligation.required_action or
                    "Map the cited obligation to a control and record supporting evidence.",
                deadline=obligation.deadline,
                citations=[reference],
                obligation_id=obligation.id,
            ))
            controls.update(obligation.metadata.get("recommended_controls", []))
        return AssessmentDraft(
            impacts=impacts,
            citations=citations,
            regulatory_text=[{"text": item.text, "citation": f"{item.regulation_id}#{item.clause_id}"}
                             for item in selected if any(impact.obligation_id == item.id for impact in impacts)],
            controls=sorted(controls),
            claim_text="\n".join(source_text),
            selected_obligations=[item for item in selected if any(impact.obligation_id == item.id for impact in impacts)],
        )

    def regenerate(self, tenant_id: str, request: ComplianceCheckRequest,
                   failed_checks: list[str]) -> AssessmentDraft:
        # The deterministic generator retries from the same source records. It never
        # edits a legal claim to conceal a verifier failure.
        return self.generate(tenant_id, request)
