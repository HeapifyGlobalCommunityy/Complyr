from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import datetime, timezone

from compliance.assessment_generator import AssessmentGenerator
from compliance.models import (
    AssessmentAssumptions,
    AssessmentStatus,
    ComplianceCheckRequest,
    ComplianceCheckResponse,
    EvidenceStatus,
    VerificationResponse,
)
from regulatory.models import AuditEvent
from regulatory.repositories import InMemoryAssessmentRepo, InMemoryAuditRepo, InMemoryProfileRepo
from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.deterministic import parse_ref
from verifier_agent.verifier.schemas import OutputType, VerifyRequest


def canonical_hash(value: dict) -> str:
    body = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class ComplianceService:
    def __init__(self, generator: AssessmentGenerator, verifier_factory,
                 assessments: InMemoryAssessmentRepo, audits: InMemoryAuditRepo,
                 profiles: InMemoryProfileRepo, claims_enabled: bool = True):
        self.generator = generator
        self.verifier_factory = verifier_factory
        self.assessments = assessments
        self.audits = audits
        self.profiles = profiles
        self.claims_enabled = claims_enabled

    async def check(self, tenant_id: str, request: ComplianceCheckRequest, *,
                    check_id: str | None = None) -> ComplianceCheckResponse:
        if check_id:
            stored = self.assessments.get(tenant_id, check_id)
            if stored is not None:
                if stored.get("request_sha256") != canonical_hash(request.model_dump(mode="json")):
                    raise ValueError("Result identity already belongs to a different request")
                return ComplianceCheckResponse.model_validate(stored)
        started = time.perf_counter()
        request_json = request.model_dump(mode="json")
        request_hash = canonical_hash(request_json)
        draft = self.generator.generate(tenant_id, request)
        first_impact_ms = int((time.perf_counter() - started) * 1000) if draft.impacts else None
        profile = self.profiles.get_profile(tenant_id) or {
            "layer": request.nbfc_layer, "products": [request.product],
            "uses_outsourcing": bool(request.vendor),
        }
        content = draft.claim_text
        # Parse public references with the verifier's existing reference parser and
        # attach the exact stored quote/span metadata from the generated draft.
        parsed_citations = []
        for impact, citation in zip(draft.impacts, draft.citations):
            parsed = parse_ref(impact.citations[0])
            parsed_citations.append(citation.model_copy(update={
                "document_id": parsed.document_id, "clause_id": parsed.clause_id,
            }))
        mapped_entities = ([{"type": "vendor", "id": request.vendor}] if request.vendor else [])
        verify_request = VerifyRequest(
            output_type=OutputType.check,
            content=content,
            citations=parsed_citations,
            context={"tenant_profile": profile, "source_text": "", "mapped_entities": mapped_entities},
        )
        verifier: VerifierAgent = self.verifier_factory(tenant_id)

        async def regenerate(old_request, verification_result):
            # Preserve the existing verifier callback contract, but pass the explicit
            # failed_checks list into the generator interface.
            repaired = self.generator.regenerate(tenant_id, request, list(verification_result.failed_checks))
            return old_request.model_copy(update={"content": repaired.claim_text,
                                                  "citations": repaired.citations})

        if self.claims_enabled:
            verified = await verifier.verify_with_repair(verify_request, tenant_id, regenerate=regenerate)
        else:
            # Reuse the existing verifier's deterministic citation/scope checks when
            # no model key is configured. It fails safe to human review.
            verified = await verifier.verify(verify_request, tenant_id, skip_claims=True)
        is_verified = verified.verdict.value == "verified"
        risk_requires_owner = bool(profile.get("risk_level") == "high" and not profile.get("human_owner"))
        review_required = (verified.human_review_required or not is_verified or risk_requires_owner
                           or draft.human_review_required)
        impacts = draft.impacts if is_verified and not risk_requires_owner else []
        # The check request does not include a trusted evidence vault reference. A
        # caller-supplied flag is not proof, so this API never marks evidence present.
        evidence_status = EvidenceStatus.unknown if not draft.impacts else EvidenceStatus.missing
        if review_required:
            status = AssessmentStatus.pending_review
        elif not draft.impacts:
            status = AssessmentStatus.insufficient_evidence
        else:
            status = AssessmentStatus.at_risk
        now = datetime.now(timezone.utc)
        verification = VerificationResponse(
            verdict=verified.verdict.value,
            action=verified.action.value,
            confidence=verified.confidence,
            citation_coverage=verified.citation_coverage,
            claims=[item.model_dump(mode="json") for item in verified.claim_results],
            citations=[item.model_dump(mode="json") for item in verified.citation_results],
            failed_checks=verified.failed_checks,
            human_review_required=review_required,
            created_at=datetime.fromisoformat(verified.created_at) if verified.created_at else now,
            sha256=verified.sha256 or canonical_hash({"failed_checks": verified.failed_checks}),
        )
        result = ComplianceCheckResponse(
            check_id=check_id or f"check_{uuid.uuid4().hex[:12]}",
            status=status,
            confidence=verified.confidence if is_verified else 0.0,
            impacted_obligations=impacts,
            recommended_controls=draft.controls if is_verified else [],
            evidence_status=evidence_status,
            human_review_required=review_required,
            verification=verification,
            regulatory_text=draft.regulatory_text if is_verified else [],
            market_practice=[],
            ai_recommendations=(draft.controls + [
                item.required_action for item in draft.impacts if item.required_action
            ] if is_verified else []),
            assumptions=AssessmentAssumptions(items=[
                "COMPLIANT requires verified evidence; caller-supplied flags are not treated as proof.",
                "AT_RISK means stored applicable obligations lack supplied evidence; it does not claim a confirmed breach.",
                "NON_COMPLIANT requires verified contradictory evidence and is not inferred from missing evidence.",
                "INSUFFICIENT_EVIDENCE means no exact applicable obligation could be verified.",
                "PENDING_REVIEW means verification failed or a required human owner is missing.",
                *(["High-risk results require a named human owner before release."] if risk_requires_owner else []),
            ]),
            failed_checks=verified.failed_checks,
            product=request.product,
            journey=request.journey,
            vendor=request.vendor,
            created_at=now,
            latency_ms=int((time.perf_counter() - started) * 1000),
            time_to_first_impact_ms=first_impact_ms,
            request_sha256=request_hash,
        )
        result.sha256 = canonical_hash(result.model_dump(mode="json", exclude={"sha256"}))
        stored = result.model_dump(mode="json")
        self.assessments.save(tenant_id, stored)
        self.audits.append(AuditEvent(
            event_id=f"evt_{uuid.uuid4().hex[:12]}", tenant_id=tenant_id,
            event_type="compliance.check.completed", resource_id=result.check_id,
            payload={"status": status.value, "sha256": verification.sha256,
                     "latency_ms": result.latency_ms, "citation_coverage": verified.citation_coverage,
                     "time_to_first_impact_ms": first_impact_ms},
        ))
        return result


def build_production_service():
    """Shared real dependencies for API and Celery; no test or model substitutes."""
    from app.config import settings
    from compliance.assessment_generator import LocalRuleAssessmentGenerator
    from regulatory.corpus_adapter import AppCorpusRepo
    from regulatory.pg_repositories import (
        PostgresAssessmentRepo, PostgresAuditRepo, PostgresProfileRepo, PostgresRegulationRepo,
    )
    from verifier_agent.verifier.ports import (
        NemotronLLMClient, PostgresTenantGraphRepo, PostgresVerificationStore,
    )

    regulations = PostgresRegulationRepo()

    def verifier_factory(tenant_id):
        return VerifierAgent(corpus=AppCorpusRepo(tenant_id, regulations),
                             graph=PostgresTenantGraphRepo(), llm=NemotronLLMClient(),
                             store=PostgresVerificationStore())

    return ComplianceService(
        generator=LocalRuleAssessmentGenerator(regulations), verifier_factory=verifier_factory,
        assessments=PostgresAssessmentRepo(), audits=PostgresAuditRepo(), profiles=PostgresProfileRepo(),
        claims_enabled=bool(settings.nvidia_api_key and settings.nvidia_api_key != "your_nvidia_api_key_here"),
    )
