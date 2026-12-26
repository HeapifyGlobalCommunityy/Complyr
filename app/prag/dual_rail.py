"""Dual-Rail Reasoning pipeline for Privacy RAG (PRAG).

Rail 1 (Authoritative Retrieval):
    Runs deny-by-default PBAC + segregated retrieval with mandatory PII redaction
    on tenant zones.

Rail 2 (Reasoning & Impact Analysis):
    Synthesizes strictly labeled statements separating regulatory requirements,
    tenant facts, and AI recommendations (Principle #4).

Verifier Gate:
    Every answer passes through ``VerifierAgent`` before release
    (Principle #1: Grounded or silent). Unsupported claims, forbidden claims,
    or cross-tenant leaks are blocked and never released.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import AbstractSet, Any, Iterable, Protocol

from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.schemas import Citation, OutputType, Verdict, VerifyRequest

from .policy import AccessDecision, DataZone, Purpose, evaluate_access
from .redactor import PIIRedactor
from .retriever import RetrievedPassage, SegregatedRetriever


class SignalLabel(str, Enum):
    """Principle #4: Fact, tenant context, and AI guidance stay visibly separate."""
    REGULATORY_REQUIREMENT = "REGULATORY_REQUIREMENT"
    TENANT_FACT = "TENANT_FACT"
    AI_RECOMMENDATION = "AI_RECOMMENDATION"


class ReleaseStatus(str, Enum):
    RELEASED = "RELEASED"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    BLOCKED = "BLOCKED"
    DENIED = "DENIED"


@dataclass(frozen=True)
class LabeledStatement:
    label: SignalLabel
    text: str
    citations: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class DraftAnswer:
    summary: str
    statements: list[LabeledStatement]
    citations: list[Citation]
    model_name: str


class ReasoningBackend(Protocol):
    model_name: str
    async def synthesize(
        self,
        query: str,
        purpose: Purpose,
        regulatory_passages: list[RetrievedPassage],
        tenant_passages: list[RetrievedPassage],
    ) -> DraftAnswer: ...


class GroundedDeterministicBackend:
    """Zero-hallucination deterministic fallback backend used when no LLM is configured."""

    model_name = "deterministic-grounded-v1"

    async def synthesize(
        self,
        query: str,
        purpose: Purpose,
        regulatory_passages: list[RetrievedPassage],
        tenant_passages: list[RetrievedPassage],
    ) -> DraftAnswer:
        statements: list[LabeledStatement] = []
        citations: list[Citation] = []
        summary_parts: list[str] = []

        for p in regulatory_passages[:3]:
            quote = p.text[:200].strip()
            cit = Citation(document_id=p.document_id, clause_id=p.clause_id, quote=quote, page=p.page)
            citations.append(cit)
            statements.append(
                LabeledStatement(
                    label=SignalLabel.REGULATORY_REQUIREMENT,
                    text=quote,
                    citations=[{"document_id": p.document_id, "clause_id": p.clause_id, "page": p.page}],
                )
            )
            summary_parts.append(quote)

        for t in tenant_passages[:3]:
            snippet = t.text[:200].strip()
            statements.append(
                LabeledStatement(
                    label=SignalLabel.TENANT_FACT,
                    text=snippet,
                    citations=[{"document_id": t.document_id, "clause_id": t.clause_id, "zone": t.zone.value}],
                )
            )

        if regulatory_passages and tenant_passages:
            statements.append(
                LabeledStatement(
                    label=SignalLabel.AI_RECOMMENDATION,
                    text=(
                        f"Review tenant controls referenced for '{purpose.value}' against "
                        "the cited regulatory requirement and attach verified evidence."
                    ),
                )
            )

        summary = " ".join(summary_parts) if summary_parts else "No authoritative regulatory passages found."
        return DraftAnswer(
            summary=summary,
            statements=statements,
            citations=citations,
            model_name=self.model_name,
        )


@dataclass(frozen=True)
class DualRailResult:
    status: ReleaseStatus
    released: bool
    purpose: str
    tenant_id: str
    allowed_zones: list[str]
    denied_zones: dict[str, str]
    redaction_counts: dict[str, int]
    summary: str
    statements: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    verification_verdict: str | None
    verification_confidence: float
    citation_coverage: float
    failed_checks: list[str]
    human_review_required: bool
    model_name: str
    timestamp: str
    audit_sha256: str


def _audit_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class DualRailPipeline:
    """Executes Rail 1 (PBAC + segregated retrieval) -> Rail 2 (reasoning) -> Verifier gate."""

    def __init__(
        self,
        retriever: SegregatedRetriever,
        verifier: VerifierAgent,
        backend: ReasoningBackend | None = None,
        redactor: PIIRedactor | None = None,
    ):
        self._retriever = retriever
        self._verifier = verifier
        self._backend = backend or GroundedDeterministicBackend()
        self._redactor = redactor or PIIRedactor.from_env()

    async def run(
        self,
        *,
        tenant_id: str,
        caller_scopes: AbstractSet[str],
        purpose: Purpose,
        query: str,
        requested_zones: Iterable[DataZone],
        output_type: OutputType = OutputType.check,
        tenant_profile: dict[str, Any] | None = None,
        limit_per_zone: int = 5,
        skip_claims: bool = False,
    ) -> DualRailResult:
        now_iso = datetime.now(timezone.utc).isoformat()
        # Redact any PII accidentally included in the caller's query string
        redacted_query = self._redactor.redact(query)
        combined_redactions: dict[str, int] = dict(redacted_query.counts)

        # ---- Rail 1: Policy-Based Access Control + Segregated Retrieval ----
        decision: AccessDecision = evaluate_access(
            tenant_id=tenant_id,
            caller_scopes=caller_scopes,
            purpose=purpose,
            requested_zones=requested_zones,
        )
        if not decision.is_allowed:
            return self._build_result(
                status=ReleaseStatus.DENIED,
                released=False,
                decision=decision,
                redaction_counts=combined_redactions,
                summary="Access denied by Privacy RAG policy.",
                statements=[],
                citations=[],
                verdict=None,
                confidence=0.0,
                citation_coverage=0.0,
                failed_checks=list(decision.denied_zones.values()),
                human_review_required=False,
                model_name=self._backend.model_name,
                timestamp=now_iso,
            )

        reg_passages, tenant_passages, retrieval_redactions = self._retriever.retrieve(
            decision,
            redacted_query.redacted_text,
            limit_per_zone=limit_per_zone,
        )
        for k, v in retrieval_redactions.items():
            combined_redactions[k] = combined_redactions.get(k, 0) + v

        # ---- Rail 2: Grounded Reasoning & Impact Analysis ----
        draft = await self._backend.synthesize(
            redacted_query.redacted_text,
            purpose,
            reg_passages,
            tenant_passages,
        )

        # ---- Verifier Gate ("grounded or silent") ----
        redacted_source_text = "\n\n".join(p.text for p in tenant_passages)
        ctx: dict[str, Any] = {"source_text": redacted_source_text}
        if tenant_profile:
            ctx["tenant_profile"] = tenant_profile

        verify_req = VerifyRequest(
            output_type=output_type,
            content=draft.summary,
            citations=draft.citations,
            context=ctx,
        )
        ver_result = await self._verifier.verify(
            verify_req,
            tenant_id=decision.tenant_id,
            skip_claims=skip_claims,
        )

        if ver_result.verdict == Verdict.failed:
            status = ReleaseStatus.BLOCKED
            released = False
            out_summary = "Output blocked by Verifier Agent due to unsupported or failed compliance checks."
            out_statements: list[dict[str, Any]] = []
        elif ver_result.verdict == Verdict.needs_human or ver_result.human_review_required:
            status = ReleaseStatus.NEEDS_HUMAN
            released = False
            out_summary = draft.summary
            out_statements = [
                {"label": s.label.value, "text": s.text, "citations": s.citations}
                for s in draft.statements
            ]
        else:
            status = ReleaseStatus.RELEASED
            released = True
            out_summary = draft.summary
            out_statements = [
                {"label": s.label.value, "text": s.text, "citations": s.citations}
                for s in draft.statements
            ]

        return self._build_result(
            status=status,
            released=released,
            decision=decision,
            redaction_counts=combined_redactions,
            summary=out_summary,
            statements=out_statements,
            citations=[c.model_dump(mode="json") for c in draft.citations],
            verdict=ver_result.verdict.value,
            confidence=ver_result.confidence,
            citation_coverage=ver_result.citation_coverage,
            failed_checks=ver_result.failed_checks,
            human_review_required=ver_result.human_review_required,
            model_name=draft.model_name,
            timestamp=now_iso,
        )

    @staticmethod
    def _build_result(
        *,
        status: ReleaseStatus,
        released: bool,
        decision: AccessDecision,
        redaction_counts: dict[str, int],
        summary: str,
        statements: list[dict[str, Any]],
        citations: list[dict[str, Any]],
        verdict: str | None,
        confidence: float,
        citation_coverage: float,
        failed_checks: list[str],
        human_review_required: bool,
        model_name: str,
        timestamp: str,
    ) -> DualRailResult:
        core = {
            "status": status.value,
            "released": released,
            "purpose": decision.purpose.value,
            "tenant_id": decision.tenant_id,
            "allowed_zones": [z.value for z in decision.allowed_zones],
            "denied_zones": decision.denied_zones,
            "redaction_counts": redaction_counts,
            "summary": summary,
            "statements": statements,
            "citations": citations,
            "verification_verdict": verdict,
            "verification_confidence": confidence,
            "citation_coverage": citation_coverage,
            "failed_checks": failed_checks,
            "human_review_required": human_review_required,
            "model_name": model_name,
            "timestamp": timestamp,
        }
        return DualRailResult(
            **{**core, "status": status},
            audit_sha256=_audit_hash(core),
        )
