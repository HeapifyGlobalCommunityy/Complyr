"""Shared LLM runtime utilities for India-scale throughput and observability.

Provides:
- Per-call structured token & latency logging (never logs prompts, PII, or API keys)
- Tenant-safe LRU/TTL cache keyed by ``(model, prompt_version, sha256(input_texts))``
- Single reused OpenAI-compatible async client pool keyed by ``(base_url, key_hash)``
- Exponential backoff retry helper for transient errors (429 / 5xx / timeout / connection)
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Sequence

logger = logging.getLogger("complyr.llm")

DEFAULT_LLM_TIMEOUT_SECONDS = 60.0
DEFAULT_LLM_MAX_RETRIES = 2


def build_cache_key(model: str, prompt_version: str, input_texts: Sequence[str]) -> str:
    """Deterministic SHA-256 cache key scoped to model, prompt version, and exact input texts."""
    h = hashlib.sha256()
    h.update(model.strip().encode("utf-8"))
    h.update(b"\x00")
    h.update(prompt_version.strip().encode("utf-8"))
    for txt in input_texts:
        h.update(b"\x00")
        h.update(txt.encode("utf-8"))
    return h.hexdigest()


class RegulatoryLLMCache:
    """Thread-safe bounded LRU + TTL cache strictly for canonical regulatory-only inputs.

    Any call marked ``contains_tenant_data=True`` ALWAYS bypasses both reads and writes
    so tenant-specific policies, customer data, or facts can never enter a shared cache.
    """

    def __init__(self, *, max_entries: int = 2048, ttl_seconds: int = 3600) -> None:
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(1, int(ttl_seconds))
        self._lock = threading.Lock()
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(
        self,
        key: str,
        *,
        contains_tenant_data: bool = False,
        now: float | None = None,
    ) -> tuple[bool, Any]:
        if contains_tenant_data:
            return False, None
        ts = time.time() if now is None else now
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return False, None
            expires_at, value = entry
            if ts >= expires_at:
                self._store.pop(key, None)
                self.misses += 1
                return False, None
            self._store.move_to_end(key)
            self.hits += 1
            return True, value

    def set(
        self,
        key: str,
        value: Any,
        *,
        contains_tenant_data: bool = False,
        now: float | None = None,
    ) -> bool:
        if contains_tenant_data:
            return False
        ts = time.time() if now is None else now
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (ts + self.ttl_seconds, value)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
        return True

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self.hits = 0
            self.misses = 0


def extract_token_usage(response: Any) -> dict[str, int]:
    """Safely extract prompt/completion/total token counts from an OpenAI-style response."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    prompt_t = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_t = int(getattr(usage, "completion_tokens", 0) or 0)
    total_t = int(getattr(usage, "total_tokens", 0) or (prompt_t + completion_t))
    return {
        "prompt_tokens": prompt_t,
        "completion_tokens": completion_t,
        "total_tokens": total_t,
    }


def log_llm_call(
    *,
    component: str,
    model: str,
    prompt_version: str,
    latency_ms: float,
    usage: dict[str, int] | None = None,
    cache_hit: bool = False,
    attempts: int = 1,
    status: str = "ok",
) -> None:
    """Emit structured JSON usage telemetry without prompts, tenant data, or API keys."""
    u = usage or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    logger.info(
        json.dumps(
            {
                "event": "llm_call",
                "component": component,
                "model": model,
                "prompt_version": prompt_version,
                "latency_ms": round(float(latency_ms), 2),
                "prompt_tokens": u["prompt_tokens"],
                "completion_tokens": u["completion_tokens"],
                "total_tokens": u["total_tokens"],
                "cache_hit": cache_hit,
                "attempts": attempts,
                "status": status,
            },
            sort_keys=True,
        )
    )


def _is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError, asyncio.TimeoutError)):
        return True
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and (status == 429 or 500 <= status < 600):
        return True
    name = type(exc).__name__.lower()
    return any(tok in name for tok in ("timeout", "ratelimit", "connection", "serviceunavailable"))


async def retry_async(
    fn: Callable[[], Awaitable[Any]],
    *,
    max_retries: int = DEFAULT_LLM_MAX_RETRIES,
    base_delay_seconds: float = 0.5,
    sleep_fn: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> tuple[Any, int]:
    """Execute ``fn`` with exponential backoff on transient failures; returns ``(result, attempts)``."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return await fn(), attempt
        except Exception as exc:
            if attempt > max_retries or not _is_transient_error(exc):
                raise
            delay = base_delay_seconds * (2 ** (attempt - 1))
            await sleep_fn(delay)


_CLIENT_LOCK = threading.Lock()
_ASYNC_CLIENTS: dict[tuple[str, str], Any] = {}


def get_shared_async_openai_client(
    api_key: str,
    base_url: str,
    *,
    timeout: float = DEFAULT_LLM_TIMEOUT_SECONDS,
) -> Any:
    """Return a reused ``AsyncOpenAI`` client keyed by ``(base_url, sha256(api_key))``."""
    key_digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
    cache_key = (base_url.rstrip("/"), key_digest)
    with _CLIENT_LOCK:
        client = _ASYNC_CLIENTS.get(cache_key)
        if client is None:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=timeout,
                max_retries=0,  # retries handled explicitly via retry_async with telemetry
            )
            _ASYNC_CLIENTS[cache_key] = client
        return client
