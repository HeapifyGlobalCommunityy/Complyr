"""Task 4 tests: LLM token/latency logging, tenant-safe caching, retry/backoff, shared client & batching."""
from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from app.llm_runtime import (
    RegulatoryLLMCache,
    build_cache_key,
    extract_token_usage,
    log_llm_call,
    retry_async,
)
from verifier_agent.verifier.llm_checks import entail_claims_batched
from verifier_agent.verifier.ports import Clause
from verifier_agent.verifier.schemas import ClaimStatus


def test_cache_key_and_tenant_data_never_cached():
    k1 = build_cache_key("m1", "v1", ("a", "b"))
    k2 = build_cache_key("m2", "v1", ("a", "b"))
    k3 = build_cache_key("m1", "v2", ("a", "b"))
    k4 = build_cache_key("m1", "v1", ("a", "c"))
    assert len({k1, k2, k3, k4}) == 4

    cache = RegulatoryLLMCache(max_entries=2, ttl_seconds=60)
    # Tenant data MUST NEVER be stored or read from shared cache
    assert cache.set(k1, {"secret": "tenant"}, contains_tenant_data=True, now=100.0) is False
    assert cache.get(k1, contains_tenant_data=True, now=100.0) == (False, None)
    assert cache.get(k1, contains_tenant_data=False, now=100.0) == (False, None)

    # Canonical regulatory data caches cleanly, respects TTL and LRU cap
    assert cache.set(k1, {"ok": 1}, contains_tenant_data=False, now=100.0) is True
    assert cache.get(k1, now=110.0) == (True, {"ok": 1})
    assert cache.get(k1, now=161.0) == (False, None)  # expired

    cache.set(k2, {"ok": 2}, now=200.0)
    cache.set(k3, {"ok": 3}, now=200.0)
    cache.set(k4, {"ok": 4}, now=200.0)  # evicts k2 (LRU)
    assert cache.get(k2, now=201.0) == (False, None)
    assert cache.get(k4, now=201.0) == (True, {"ok": 4})


def test_token_usage_extraction_and_structured_logging(caplog):
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=120, completion_tokens=45, total_tokens=165))
    usage = extract_token_usage(resp)
    assert usage == {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165}
    assert extract_token_usage(SimpleNamespace()) == {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    with caplog.at_level(logging.INFO, logger="complyr.llm"):
        log_llm_call(
            component="semantic_diff",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            prompt_version="semantic-diff-v1",
            latency_ms=42.756,
            usage=usage,
            cache_hit=False,
            attempts=2,
        )
    rec = json.loads(caplog.records[-1].message)
    assert rec["event"] == "llm_call"
    assert rec["total_tokens"] == 165
    assert rec["attempts"] == 2
    assert rec["latency_ms"] == 42.76


def test_retry_async_exponential_backoff_and_non_transient_fail_fast():
    delays: list[float] = []

    async def fake_sleep(d: float):
        delays.append(d)

    calls = 0

    async def flaky():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise TimeoutError("transient timeout")
        return "ok"

    result, attempts = asyncio.run(retry_async(flaky, max_retries=2, base_delay_seconds=0.5, sleep_fn=fake_sleep))
    assert result == "ok" and attempts == 3
    assert delays == [0.5, 1.0]

    bad_calls = 0

    async def non_transient():
        nonlocal bad_calls
        bad_calls += 1
        raise ValueError("bad request")

    with pytest.raises(ValueError, match="bad request"):
        asyncio.run(retry_async(non_transient, max_retries=3, sleep_fn=fake_sleep))
    assert bad_calls == 1


def test_entail_claims_batched_reduces_llm_calls_and_handles_missing_items():
    class _FakeCorpus:
        async def get_clause(self, document_id: str, clause_id: str):
            return Clause(id=clause_id, document_id=document_id, text="LSPs shall store data in India.")

    class _BatchLLM:
        model_name = "stub/batch-verifier"

        def __init__(self):
            self.calls = 0

        async def complete_json(self, system: str, user: str) -> dict:
            self.calls += 1
            # Deliberately omit index 2 to verify safe per-claim fallback to not_found.
            return {
                "results": [
                    {"index": 0, "status": "supported", "reason": "Direct match"},
                    {"index": 1, "status": "contradicted", "reason": "Opposite"},
                ]
            }

    llm = _BatchLLM()
    claims = [
        {"text": "Data in India", "kind": "regulatory", "document_id": "1", "clause_id": "1"},
        {"text": "Data offshore", "kind": "regulatory", "document_id": "1", "clause_id": "1"},
        {"text": "Omitted claim", "kind": "regulatory", "document_id": "1", "clause_id": "1"},
        {"text": "No citation", "kind": "regulatory", "document_id": None, "clause_id": None},
    ]
    out = asyncio.run(entail_claims_batched(llm, _FakeCorpus(), claims, batch_size=8))
    assert llm.calls == 1  # 3 cited claims verified in a SINGLE batched LLM call!
    assert [r.status for r in out] == [
        ClaimStatus.supported,
        ClaimStatus.contradicted,
        ClaimStatus.not_found,  # omitted by model -> safe fail-closed
        ClaimStatus.not_found,  # missing citation -> skipped without LLM call
    ]
