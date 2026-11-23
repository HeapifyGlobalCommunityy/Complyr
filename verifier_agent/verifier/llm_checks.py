"""Layers 2-3: claim decomposition + entailment. Uses an LLM that is NOT the generator."""
from __future__ import annotations
import asyncio

from .ports import CorpusRepo, LLMClient
from .schemas import Citation, ClaimResult, ClaimStatus

DECOMPOSE_SYSTEM = """You split a compliance answer into atomic, independently checkable claims.
Return JSON only: {"claims":[{"text":str,"kind":"regulatory"|"tenant_fact",
"document_id":str|null,"clause_id":str|null}]}
- regulatory: a statement about what a rule requires. Attach the cited document_id/clause_id.
- tenant_fact: a statement about the customer's own policy/product/journey.
- One fact per claim. Do not add facts that are not in the answer."""

ENTAIL_SYSTEM = """You are a strict compliance verifier. Given a CLAIM and a SOURCE passage,
decide if the SOURCE alone supports the claim.
Return JSON only: {"status":"supported"|"contradicted"|"not_found","reason":str}
- supported: the source clearly states or directly implies the claim.
- contradicted: the source states the opposite or different terms (amount, days, actor).
- not_found: the source is silent on the claim.
Never use outside knowledge."""


async def decompose(llm: LLMClient, answer: str, citations: list[Citation]) -> list[dict]:
    cites = "\n".join(f"- {c.document_id} / {c.clause_id}" for c in citations)
    out = await llm.complete_json(DECOMPOSE_SYSTEM, f"ANSWER:\n{answer}\n\nCITATIONS:\n{cites}")
    return out.get("claims", [])


async def _entail_one(llm: LLMClient, corpus: CorpusRepo, claim: dict, source_text: str,
                      sem: asyncio.Semaphore) -> ClaimResult:
    base = dict(text=claim["text"], kind=claim.get("kind", "regulatory"),
                document_id=claim.get("document_id"), clause_id=claim.get("clause_id"))

    if base["kind"] == "tenant_fact":
        passage = source_text
        if not passage:
            return ClaimResult(**base, status=ClaimStatus.not_found,
                               reason="No customer source text supplied to verify against")
    else:
        if not (base["document_id"] and base["clause_id"]):
            return ClaimResult(**base, status=ClaimStatus.not_found, reason="Regulatory claim has no citation")
        clause = await corpus.get_clause(base["document_id"], base["clause_id"])
        if clause is None:
            return ClaimResult(**base, status=ClaimStatus.not_found, reason="Cited clause does not exist")
        passage = clause.text

    async with sem:
        out = await llm.complete_json(ENTAIL_SYSTEM, f"CLAIM:\n{claim['text']}\n\nSOURCE:\n{passage}")
    try:
        status = ClaimStatus(out.get("status", "not_found"))
    except ValueError:
        status = ClaimStatus.not_found
    return ClaimResult(**base, status=status, reason=out.get("reason", ""))


async def entail_claims(llm: LLMClient, corpus: CorpusRepo, claims: list[dict],
                        source_text: str = "", concurrency: int = 5) -> list[ClaimResult]:
    sem = asyncio.Semaphore(concurrency)
    return await asyncio.gather(*[_entail_one(llm, corpus, c, source_text, sem) for c in claims])
