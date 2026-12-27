"""Sliding-window API rate limiting with optional Redis backend.

Uses Redis when ``REDIS_URL`` is reachable (shared across multiple API workers)
and falls back cleanly to a thread-safe in-memory window for single-process
deployments and tests. Never leaks raw API keys into keys or logs — hashes
identifiers with SHA-256 before storage.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections import deque

from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class InMemoryRateLimiter:
    """Thread-safe fixed/sliding window limiter for local/single-worker runs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, bucket: str, limit: int, window_seconds: int = 60, *, now: float | None = None) -> tuple[bool, int, int]:
        ts = time.time() if now is None else now
        cutoff = ts - window_seconds
        with self._lock:
            q = self._buckets.setdefault(bucket, deque())
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(window_seconds - (ts - q[0])))
                return False, 0, retry_after
            q.append(ts)
            remaining = max(0, limit - len(q))
            return True, remaining, 0


class RedisRateLimiter:
    """Atomic sorted-set sliding window limiter backed by Redis."""

    def __init__(self, redis_url: str) -> None:
        import redis  # lazy import so host runs without redis still work

        self._client = redis.Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)

    def allow(self, bucket: str, limit: int, window_seconds: int = 60) -> tuple[bool, int, int]:
        now = time.time()
        cutoff = now - window_seconds
        key = f"complyr:rl:{bucket}"
        pipe = self._client.pipeline()
        pipe.zremrangebyscore(key, 0, cutoff)
        pipe.zcard(key)
        _, current = pipe.execute()
        if int(current) >= limit:
            return False, 0, max(1, window_seconds)
        member = f"{now:.6f}:{threading.get_ident()}"
        pipe = self._client.pipeline()
        pipe.zadd(key, {member: now})
        pipe.expire(key, window_seconds + 5)
        pipe.execute()
        return True, max(0, limit - int(current) - 1), 0


def _caller_bucket(request: Request) -> str:
    tenant_id = getattr(request.state, "tenant_id", None)
    key_id = getattr(request.state, "api_key_id", None)
    if tenant_id and key_id:
        ident = f"tenant:{tenant_id}:key:{key_id}"
    else:
        host = request.client.host if request.client else "unknown"
        ident = f"ip:{host}"
    method_group = "write" if request.method in {"POST", "PUT", "PATCH", "DELETE"} else "read"
    return f"{method_group}:{_hash_key(ident)}"


def build_default_limiter() -> InMemoryRateLimiter | RedisRateLimiter:
    redis_url = os.getenv("REDIS_URL", "").strip()
    backend = os.getenv("RATE_LIMIT_BACKEND", "memory").strip().lower()
    fail_closed = os.getenv("RATE_LIMIT_FAIL_CLOSED", "false").strip().lower() == "true"
    if redis_url and backend == "redis":
        try:
            limiter = RedisRateLimiter(redis_url)
            limiter._client.ping()
            return limiter
        except Exception as exc:
            logger.error(
                "Redis rate limiter unavailable (%s); fail_closed=%s",
                type(exc).__name__,
                fail_closed,
            )
            if fail_closed:
                raise RuntimeError("Redis rate limiter is required (RATE_LIMIT_FAIL_CLOSED=true) but unavailable") from exc
            logger.warning("Falling back to per-process InMemoryRateLimiter; multi-replica limits are NOT shared.")
    return InMemoryRateLimiter()


_DEFAULT_LIMITER = InMemoryRateLimiter()


async def rate_limit_middleware(request: Request, call_next, *, limiter=None):
    enabled = os.getenv("RATE_LIMIT_ENABLED", "true").strip().lower() == "true"
    if not enabled or request.url.path in {"/health", "/console"}:
        return await call_next(request)

    is_write = request.method in {"POST", "PUT", "PATCH", "DELETE"}
    limit = int(os.getenv("RATE_LIMIT_WRITE_PER_MINUTE", "60")) if is_write else int(
        os.getenv("RATE_LIMIT_REQUESTS_PER_MINUTE", "300")
    )
    active = limiter or _DEFAULT_LIMITER
    bucket = _caller_bucket(request)
    allowed, remaining, retry_after = active.allow(bucket, limit=limit, window_seconds=60)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={
                "error": {
                    "code": "RATE_LIMITED",
                    "message": "Rate limit exceeded. Retry later.",
                    "request_id": getattr(request.state, "request_id", "req_unknown"),
                }
            },
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
            },
        )
    response = await call_next(request)
    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
    return response
