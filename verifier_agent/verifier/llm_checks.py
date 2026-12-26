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


ENTAIL_BATCH_SYSTEM = """You are a strict compliance verifier. Given numbered items each containing a CLAIM and a SOURCE passage,
decide independently for EACH item whether its SOURCE alone supports its CLAIM.
Return JSON only: {"results":[{"index":int,"status":"supported"|"contradicted"|"not_found","reason":str}]}
- supported: the source clearly states or directly implies the claim.
- contradicted: the source states the opposite or different terms (amount, days, actor).
- not_found: the source is silent on the claim.
Never use outside knowledge."""


async def _entail_batch(
    llm: LLMClient,
    items: list[tuple[dict, str]],
    sem: asyncio.Semaphore,
) -> list[ClaimResult]:
    """Verify multiple ``(claim, passage)`` pairs in a single LLM call with safe per-item fallback."""
    if not items:
        return []
    if len(items) == 1:
        claim, passage = items[0]
        base = dict(text=claim["text"], kind=claim.get("kind", "regulatory"),
                    document_id=claim.get("document_id"), clause_id=claim.get("clause_id"))
        async with sem:
            out = await llm.complete_json(ENTAIL_SYSTEM, f"CLAIM:\n{claim['text']}\n\nSOURCE:\n{passage}")
        try:
            status = ClaimStatus(out.get("status", "not_found"))
        except ValueError:
            status = ClaimStatus.not_found
        return [ClaimResult(**base, status=status, reason=out.get("reason", ""))]

    parts = [
        f"ITEM {idx}:\nCLAIM: {claim['text']}\nSOURCE: {passage}"
        for idx, (claim, passage) in enumerate(items)
    ]
    async with sem:
        out = await llm.complete_json(ENTAIL_BATCH_SYSTEM, "\n\n".join(parts))

    raw_results = out.get("results") if isinstance(out, dict) else None
    by_idx: dict[int, dict] = {}
    if isinstance(raw_results, list):
        for r in raw_results:
            if isinstance(r, dict) and isinstance(r.get("index"), int):
                by_idx[r["index"]] = r

    results: list[ClaimResult] = []
    for idx, (claim, _) in enumerate(items):
        base = dict(text=claim["text"], kind=claim.get("kind", "regulatory"),
                    document_id=claim.get("document_id"), clause_id=claim.get("clause_id"))
        entry = by_idx.get(idx)
        if entry is None:
            results.append(ClaimResult(**base, status=ClaimStatus.not_found,
                                       reason="Batched verifier omitted result for claim"))
            continue
        try:
            status = ClaimStatus(entry.get("status", "not_found"))
        except ValueError:
            status = ClaimStatus.not_found
        results.append(ClaimResult(**base, status=status, reason=entry.get("reason", "")))
    return results


async def entail_claims_batched(
    llm: LLMClient,
    corpus: CorpusRepo,
    claims: list[dict],
    source_text: str = "",
    *,
    batch_size: int = 8,
    concurrency: int = 5,
) -> list[ClaimResult]:
    """Batch regulatory claims together while preserving order and deterministic missing-source handling."""
    ordered: list[ClaimResult | None] = [None] * len(claims)
    pending: list[tuple[int, dict, str]] = []

    for pos, claim in enumerate(claims):
        base = dict(text=claim["text"], kind=claim.get("kind", "regulatory"),
                    document_id=claim.get("document_id"), clause_id=claim.get("clause_id"))
        if base["kind"] == "tenant_fact":
            if not source_text:
                ordered[pos] = ClaimResult(**base, status=ClaimStatus.not_found,
                                           reason="No customer source text supplied to verify against")
                continue
            pending.append((pos, claim, source_text))
        else:
            if not (base["document_id"] and base["clause_id"]):
                ordered[pos] = ClaimResult(**base, status=ClaimStatus.not_found,
                                           reason="Regulatory claim has no citation")
                continue
            clause = await corpus.get_clause(base["document_id"], base["clause_id"])
            if clause is None:
                ordered[pos] = ClaimResult(**base, status=ClaimStatus.not_found,
                                           reason="Cited clause does not exist")
                continue
            pending.append((pos, claim, clause.text))

    sem = asyncio.Semaphore(max(1, concurrency))
    step = max(1, batch_size)
    chunks = [pending[i : i + step] for i in range(0, len(pending), step)]
    batch_outputs = await asyncio.gather(
        *[_entail_batch(llm, [(c, p) for _, c, p in ch], sem) for ch in chunks]
    )
    for ch, out_list in zip(chunks, batch_outputs):
        for (pos, _, _), res in zip(ch, out_list):
            ordered[pos] = res

    return [r for r in ordered if r is not None]


async def entail_claims(llm: LLMClient, corpus: CorpusRepo, claims: list[dict],
                        source_text: str = "", concurrency: int = 5) -> list[ClaimResult]:
    sem = asyncio.Semaphore(concurrency)
    return await asyncio.gather(*[_entail_one(llm, corpus, c, source_text, sem) for c in claims])
