"""Tests for production hardening additions: rate limiting, S3 WORM, JWKS cache, CI & Docker targets."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.oidc_auth import JWKSClient, OIDCAuthError
from app.rate_limit import InMemoryRateLimiter, rate_limit_middleware
from app.storage_s3 import S3WormStorage


def test_rate_limiter_enforces_429_and_headers(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS_PER_MINUTE", "2")
    monkeypatch.setenv("RATE_LIMIT_WRITE_PER_MINUTE", "1")
    limiter = InMemoryRateLimiter()
    app = FastAPI()

    @app.middleware("http")
    async def rl(request: Request, call_next):
        return await rate_limit_middleware(request, call_next, limiter=limiter)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/v1/items")
    def items():
        return {"items": []}

    @app.post("/v1/items")
    def create_item():
        return {"created": True}

    client = TestClient(app)
    # /health is exempt from rate limits
    for _ in range(5):
        assert client.get("/health").status_code == 200

    # Read bucket allows 2, blocks 3rd
    r1 = client.get("/v1/items")
    assert r1.status_code == 200 and r1.headers["X-RateLimit-Remaining"] == "1"
    r2 = client.get("/v1/items")
    assert r2.status_code == 200 and r2.headers["X-RateLimit-Remaining"] == "0"
    r3 = client.get("/v1/items")
    assert r3.status_code == 429 and int(r3.headers["Retry-After"]) >= 1

    # Write bucket is separate: allows 1, blocks 2nd
    assert client.post("/v1/items").status_code == 200
    assert client.post("/v1/items").status_code == 429


def test_s3_worm_storage_india_region_and_integrity():
    with pytest.raises(ValueError, match="outside approved India regions"):
        S3WormStorage("my-bucket", region="us-east-1", client=object())

    store: dict[str, bytes] = {}
    calls: list[dict] = []

    class FakeS3:
        def put_object(self, **kwargs):
            calls.append(kwargs)
            store[kwargs["Key"]] = kwargs["Body"]

        def get_object(self, **kwargs):
            return {"Body": io.BytesIO(store[kwargs["Key"]])}

    s3 = S3WormStorage("complyr-worm", region="ap-south-1", lock_mode="COMPLIANCE", retention_days=30, client=FakeS3())
    payload = b"%PDF-1.7 test"
    digest = s3.put_bytes("rbi/1/test.pdf", payload)
    assert digest == hashlib.sha256(payload).hexdigest()
    assert calls[0]["ObjectLockMode"] == "COMPLIANCE"
    assert calls[0]["Metadata"]["sha256"] == digest
    assert s3.get_bytes("rbi/1/test.pdf", expected_sha256=digest) == payload

    with pytest.raises(ValueError, match="Integrity check failed"):
        s3.get_bytes("rbi/1/test.pdf", expected_sha256="0" * 64)


def test_jwks_client_requires_https_and_caches():
    with pytest.raises(ValueError, match="https://"):
        JWKSClient("http://idp.example.com/jwks")

    hits = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        return httpx.Response(200, json={"keys": [{"kty": "RSA", "kid": "k1"}]})

    jwks = JWKSClient("https://idp.example.com/jwks", transport=httpx.MockTransport(handler))
    assert jwks.get_jwks()["keys"][0]["kid"] == "k1"
    assert jwks.get_jwks()["keys"][0]["kid"] == "k1"
    assert hits == 1
    assert jwks.get_jwks(force_refresh=True)["keys"][0]["kid"] == "k1"
    assert hits == 2

    def bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"not_keys": []})

    with pytest.raises(OIDCAuthError):
        JWKSClient("https://idp.example.com/bad", transport=httpx.MockTransport(bad_handler)).get_jwks()


def test_dockerfile_ner_target_and_integration_workflow_exist():
    root = Path(__file__).resolve().parents[1]
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "AS base" in dockerfile
    assert "AS ner" in dockerfile
    assert "requirements-ner.txt" in dockerfile

    workflow = (root / ".github" / "workflows" / "integration.yml").read_text(encoding="utf-8")
    assert "postgres:16-alpine" in workflow
    assert "redis:7-alpine" in workflow
    assert "alembic upgrade head" in workflow

    roles_sql = (root / "deploy" / "postgres" / "init-roles.sql").read_text(encoding="utf-8")
    assert "complyr_migrator" in roles_sql
    assert "complyr_app" in roles_sql
