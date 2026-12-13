from __future__ import annotations

import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

_agent_root = str(Path(__file__).resolve().parents[1] / "Applicability-Agent")
if _agent_root not in sys.path:
    sys.path.insert(0, _agent_root)
from compli_core.decision_engine.engine import ApplicabilityDecisionEngine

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
    human_review_required: bool = False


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
        obligations = self.regulations.list_all_obligations(tenant_id)
        clauses_by_reg = {
            regulation.id: self.regulations.list_clauses(tenant_id, regulation.id) or []
            for regulation in regs
        }
        selected_ids: set[str] = set()
        needs_review = False
        profile = self._company_profile(tenant_id, request)
        for regulation in regs:
            if regulation.status.value != "active":
                continue
            candidate_clauses = []
            for clause in clauses_by_reg[regulation.id]:
                candidates = [item for item in clause.obligations if item.scope_confirmed]
                unconfirmed = [item for item in clause.obligations if not item.scope_confirmed]
                needs_review = needs_review or bool(unconfirmed)
                for obligation in candidates:
                    candidate_clauses.append({
                        "clause_id": obligation.id,
                        "clause_number": clause.id,
                        "heading": clause.text[:120],
                        "text": obligation.text,
                        "criteria": {
                            "target_layers": [self._normalise_layer(item) for item in obligation.nbfc_layers],
                            "relevant_products": obligation.products,
                            "customer_types": obligation.customer_types,
                            "relevant_journeys": obligation.journeys,
                            "relevant_data_elements": obligation.data_elements,
                            "requires_lsp_usage": obligation.outsourcing_relevant,
                        },
                    })
            if not candidate_clauses:
                continue
            result = ApplicabilityDecisionEngine.evaluate(profile, {
                "id": regulation.id,
                "title": regulation.title,
                "circular_number": regulation.id,
                "version": regulation.version,
                "document_scope_criteria": {},
                "clauses": candidate_clauses,
            })
            # The existing agent returns its selected clauses as supporting_clauses.
            # Its response does not define an ``applicable_clause_ids`` field.
            selected_ids.update(
                item["clause_id"] for item in result.get("supporting_clauses", [])
                if item.get("clause_id")
            )
            needs_review = needs_review or result.get("human_review_required", False)
        selected = [item for item in obligations if item.id in selected_ids]
        regulation_map = {item.id: item for item in regs}
        impacts = []
        citations = []
        source_text = []
        controls = set()
        for obligation in selected:
            regulation = regulation_map[obligation.regulation_id]
            clause_list = clauses_by_reg.get(regulation.id, [])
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
            human_review_required=needs_review,
        )

    @staticmethod
    def _company_profile(tenant_id: str, request: ComplianceCheckRequest) -> dict:
        return {
            "id": tenant_id,
            "name": tenant_id,
            "layer": LocalRuleAssessmentGenerator._normalise_layer(request.nbfc_layer),
            "products_offered": [request.product],
            "customer_types": [request.customer_type],
            "journeys": [request.journey],
            "data_elements": request.data_elements,
            "uses_lending_service_providers": bool(request.vendor),
        }

    @staticmethod
    def _normalise_layer(value: str) -> str:
        aliases = {
            "base_layer": "NBFC-BL", "middle_layer": "NBFC-ML",
            "upper_layer": "NBFC-UL", "top_layer": "NBFC-TL",
        }
        return aliases.get(value.lower().replace(" ", "_"), value)

    def regenerate(self, tenant_id: str, request: ComplianceCheckRequest,
                   failed_checks: list[str]) -> AssessmentDraft:
        # The deterministic generator retries from the same source records. It never
        # edits a legal claim to conceal a verifier failure.
        return self.generate(tenant_id, request)
