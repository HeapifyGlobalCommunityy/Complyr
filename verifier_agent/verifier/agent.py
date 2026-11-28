from __future__ import annotations
import hashlib
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable

from . import deterministic as det
from .llm_checks import decompose, entail_claims
from .ports import AuditHook, CorpusRepo, LLMClient, TenantGraphRepo, VerificationStore
from .schemas import Action, ClaimStatus, VerificationResult, Verdict, VerifyRequest


@dataclass
class VerifierPolicy:
    pass_threshold: float = 0.90      # confidence needed for `verified`
    escalate_below: float = 0.60      # below this -> needs_human
    max_retries: int = 2
    min_cohort_size: int = 10         # k-anonymity floor for peer insights


Regenerate = Callable[[VerifyRequest, VerificationResult], Awaitable[VerifyRequest]]


class VerifierAgent:
    """Grounded or silent: nothing passes unless EVERY claim is supported by a cited source."""

    def __init__(self, corpus: CorpusRepo, graph: TenantGraphRepo, llm: LLMClient,
                 policy: VerifierPolicy | None = None, store: VerificationStore | None = None,
                 audit: AuditHook | None = None):
        self.corpus, self.graph, self.llm = corpus, graph, llm
        self.policy = policy or VerifierPolicy()
        self.store, self.audit = store, audit

    # ---------- single pass ----------
    async def verify(self, req: VerifyRequest, tenant_id: str, *, skip_claims: bool = False) -> VerificationResult:
        t0 = time.perf_counter()
        failed: list[str] = []

        # Layer 1: deterministic ---------------------------------------------
        cite_results = [await det.verify_citation(c, self.corpus) for c in req.citations]
        for r in cite_results:
            failed += [f"{i}:{r.document_id}/{r.clause_id}" for i in r.issues if i in det.HARD_ISSUES]

        failed += det.check_forbidden_claims(req.content)

        if mp := req.context.get("market_practice"):
            failed += det.check_market_practice(mp, self.policy.min_cohort_size)

        if ents := req.context.get("mapped_entities"):
            failed += await det.check_tenant_scope(tenant_id, ents, self.graph)

        if profile := req.context.get("tenant_profile"):
            for c in req.citations:
                clause = await self.corpus.get_clause(c.document_id, c.clause_id)
                if clause:
                    failed += det.check_applicability(clause, profile)

        if req.output_type.value == "evidence":
            failed += det.check_evidence(req.context)

        # Layer 2-3: claims + entailment (skipped if a hard failure already exists)
        claim_results = []
        if not failed and not skip_claims:
            claims = await decompose(self.llm, req.content, req.citations)
            claim_results = await entail_claims(self.llm, self.corpus, claims,
                                                req.context.get("source_text", ""))
            for c in claim_results:
                if c.status == ClaimStatus.contradicted:
                    failed.append(f"CONTRADICTED:{c.text[:80]}")
                elif c.status == ClaimStatus.not_found:
                    failed.append(f"UNSUPPORTED:{c.text[:80]}")      # grounded or silent

        result = self._decide(req, cite_results, claim_results, failed)
        result.latency_ms = int((time.perf_counter() - t0) * 1000)
        result.model_versions = {"verifier_llm": self.llm.model_name}
        return result

    # ---------- verdict logic ----------
    def _decide(self, req, cite_results, claim_results, failed) -> VerificationResult:
        p = self.policy
        total = len(claim_results)
        supported = sum(c.status == ClaimStatus.supported for c in claim_results)
        reg = [c for c in claim_results if c.kind == "regulatory"]
        coverage = round(sum(c.status == ClaimStatus.supported for c in reg) / len(reg), 3) if reg else 1.0

        cite_score = (sum(not r.hard_failure for r in cite_results) / len(cite_results)) if cite_results else 0.0
        claim_score = (supported / total) if total else 0.0
        confidence = round(0.4 * cite_score + 0.6 * claim_score, 3) if total else round(cite_score * 0.5, 3)

        base = dict(confidence=confidence, citation_results=cite_results, claim_results=claim_results,
                    failed_checks=failed, citation_coverage=coverage)

        if failed:      # any hard failure, contradiction or unsupported claim
            return VerificationResult(verdict=Verdict.failed, action=Action.repair, **base)

        if total == 0 or confidence < p.escalate_below:
            return VerificationResult(verdict=Verdict.needs_human, action=Action.escalate,
                                      human_review_required=True, **base)

        if confidence < p.pass_threshold:       # e.g. answer has no citations at all
            return VerificationResult(verdict=Verdict.partially_verified, action=Action.repair, **base)

        # fully grounded. High-risk outputs still need a named human owner.
        if req.context.get("risk_level") == "high" and not req.context.get("approved_by"):
            return VerificationResult(verdict=Verdict.needs_human, action=Action.escalate,
                                      human_review_required=True, **base)

        return VerificationResult(verdict=Verdict.verified, action=Action.pass_, **base)

    # ---------- repair loop ----------
    async def verify_with_repair(self, req: VerifyRequest, tenant_id: str,
                                 regenerate: Regenerate | None = None) -> VerificationResult:
        attempt = 1
        while True:
            result = await self.verify(req, tenant_id)
            result.attempts = attempt
            if result.action in (Action.pass_, Action.escalate):
                break
            if regenerate is None or attempt > self.policy.max_retries:
                # out of retries: never silently ship an unverified answer
                if result.verdict == Verdict.failed:
                    result.action = Action.block
                else:
                    result.verdict, result.action = Verdict.needs_human, Action.escalate
                    result.human_review_required = True
                break
            req = await regenerate(req, result)
            attempt += 1

        result.created_at = datetime.now(timezone.utc).isoformat()
        result.sha256 = hashlib.sha256(
            result.model_dump_json(exclude={"id", "sha256", "latency_ms"}).encode()).hexdigest()

        if self.store:
            result.id = await self.store.save(tenant_id, req, result)
        if self.audit:
            await self.audit(tenant_id, "verification.completed",
                             {"id": result.id, "verdict": result.verdict, "attempts": result.attempts,
                              "sha256": result.sha256})
        return result
