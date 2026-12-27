"""Regression tests for audit findings F-01, F-02 (helper), F-03, F-04, F-05, F-07, F-11."""
from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.assurance_portal.router import router as assurance_router
from app.assurance_portal.service import AssuranceGrantRequest, AssurancePortalService
from app.config import validate_runtime_config
from app.prag.redactor import PIIRedactor
from app.rate_limit import InMemoryRateLimiter, build_default_limiter
from app.security import security_headers_middleware


def _assurance_app(svc: AssurancePortalService, caller_tenant: str) -> FastAPI:
    app = FastAPI()
    app.state.assurance_portal_service = svc

    @app.middleware("http")
    async def inject_tenant(request: Request, call_next):
        request.state.tenant_id = caller_tenant
        return await call_next(request)

    app.include_router(assurance_router)
    return app


def test_f01_and_f03_assurance_grant_verify_enforces_tenant_and_header():
    svc = AssurancePortalService()
    issued = svc.create_grant(
        "tenant-a",
        AssuranceGrantRequest(
            viewer_email="auditor@example.com",
            viewer_role="STATUTORY_AUDITOR",
            allowed_export_ids=["EXP-1"],
            purpose="Annual audit review",
            ttl_hours=24,
        ),
    )

    # Same tenant with X-Assurance-Token succeeds.
    client_a = TestClient(_assurance_app(svc, "tenant-a"))
    ok = client_a.get(
        "/v1/assurance/grants/verify",
        headers={"X-Assurance-Token": issued.portal_token},
        params={"export_id": "EXP-1"},
    )
    assert ok.status_code == 200
    assert ok.json()["tenant_id"] == "tenant-a"

    # Query-string token is rejected (F-03).
    qs = client_a.get(f"/v1/assurance/grants/verify?token={issued.portal_token}")
    assert qs.status_code == 400

    # Cross-tenant caller CANNOT verify or inspect tenant-a's grant (F-01).
    client_b = TestClient(_assurance_app(svc, "tenant-b"))
    denied = client_b.get(
        "/v1/assurance/grants/verify",
        headers={"X-Assurance-Token": issued.portal_token},
        params={"export_id": "EXP-1"},
    )
    assert denied.status_code == 403


def test_f04_rate_limiter_logs_and_supports_fail_closed(monkeypatch, caplog):
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_FAIL_CLOSED", "false")

    class _BoomRedis:
        def __init__(self, _url):
            pass

        def _client_ping(self):
            raise ConnectionError("redis down")

        @property
        def _client(self):
            return type("C", (), {"ping": self._client_ping})()

    monkeypatch.setattr("app.rate_limit.RedisRateLimiter", _BoomRedis)
    with caplog.at_level(logging.WARNING, logger="app.rate_limit"):
        lim = build_default_limiter()
    assert isinstance(lim, InMemoryRateLimiter)
    assert any("Redis rate limiter unavailable" in r.message for r in caplog.records)
    assert any("InMemoryRateLimiter" in r.message for r in caplog.records)

    monkeypatch.setenv("RATE_LIMIT_FAIL_CLOSED", "true")
    with pytest.raises(RuntimeError, match="RATE_LIMIT_FAIL_CLOSED"):
        build_default_limiter()


def test_f05_redactor_blocks_zero_width_and_fullwidth_aadhaar():
    redactor = PIIRedactor("synthetic-audit-secret-value-not-real")
    zw = redactor.redact("Aadhaar 2345\u200b6789\u200b0124")
    assert zw.counts.get("AADHAAR") == 1
    assert "2345" not in zw.redacted_text

    bidi = redactor.redact("Aadhaar \u202a2345\u20606789\ufeff0124\u202c")
    assert bidi.counts.get("AADHAAR") == 1
    assert "6789" not in bidi.redacted_text

    # Fullwidth digits (NFKC-normalized)
    fw = redactor.redact("Aadhaar \uff12\uff13\uff14\uff15 \uff16\uff17\uff18\uff19 \uff10\uff11\uff12\uff14")
    assert fw.counts.get("AADHAAR") == 1
    assert "\uff12" not in fw.redacted_text

    # Regulatory date remains untouched
    reg = redactor.redact("Circular effective 01 April 2025")
    assert reg.redacted_text == "Circular effective 01 April 2025"


def test_f07_security_headers_registered_outermost_in_main():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text(encoding="utf-8")
    sec_pos = src.index("async def security_headers(")
    auth_pos = src.index("async def api_key_authentication(")
    rl_pos = src.index("async def rate_limiting(")
    # FastAPI executes middleware LIFO: security_headers must be registered AFTER auth and rate limiting.
    assert sec_pos > auth_pos
    assert sec_pos > rl_pos

    # Sanity-check header helper emits nosniff / DENY even on 401.
    app = FastAPI()

    @app.middleware("http")
    async def sec(request: Request, call_next):
        return await security_headers_middleware(request, call_next)

    @app.get("/deny")
    def deny():
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": "denied"}, status_code=401)

    resp = TestClient(app).get("/deny")
    assert resp.status_code == 401
    assert resp.headers.get("x-content-type-options") == "nosniff"


def test_f11_validate_runtime_config_fails_closed_in_production(monkeypatch):
    monkeypatch.setenv("COMPLYR_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://complyr:change-this-local-password@localhost:5432/complyr")
    with pytest.raises(RuntimeError, match="non-default secret"):
        validate_runtime_config()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://complyr:strong-real-secret@db:5432/complyr")
    validate_runtime_config()

    monkeypatch.setenv("COMPLYR_ENV", "development")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://complyr:change-this-local-password@localhost:5432/complyr")
    validate_runtime_config()


def test_f09_redis_regulatory_llm_cache_and_tenant_bypass():
    from app.llm_runtime import RedisRegulatoryLLMCache

    store: dict[str, bytes] = {}

    class _FakeRedis:
        def get(self, key: str):
            return store.get(key)

        def setex(self, key: str, _ttl: int, value: str):
            store[key] = value.encode("utf-8")

    cache = RedisRegulatoryLLMCache.__new__(RedisRegulatoryLLMCache)
    cache.ttl_seconds = 60
    cache.prefix = "complyr:llm:reg:"
    cache._client = _FakeRedis()

    # Tenant data MUST NEVER be read from or written to the shared Redis cache.
    assert cache.set("k-tenant", {"secret": "x"}, contains_tenant_data=True) is False
    assert cache.get("k-tenant", contains_tenant_data=True) == (False, None)
    assert store == {}

    # Canonical regulatory outputs round-trip cleanly across replicas.
    assert cache.set("k-reg", {"changes": [1, 2]}, contains_tenant_data=False) is True
    assert cache.get("k-reg", contains_tenant_data=False) == (True, {"changes": [1, 2]})
    assert cache.get("k-reg", contains_tenant_data=True) == (False, None)


def test_f08_postgres_alert_dlq_store_persists_and_isolates_tenants():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.alerts_dlq import PostgresAlertDLQStore, ReliableAlertDispatcher
    from app.alerts_dlq_orm import AlertDeliveryORM

    engine = create_engine("sqlite:///:memory:")
    AlertDeliveryORM.__table__.create(bind=engine)
    sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    store = PostgresAlertDLQStore(session_factory=sf)

    escalated: list[str] = []

    def always_fail(_ch, _payload):
        raise ConnectionError("webhook 503")

    dispatcher = ReliableAlertDispatcher(
        always_fail,
        max_attempts=2,
        base_backoff_seconds=0.0,
        escalation_handler=lambda r: escalated.append(r.alert_id),
        store=store,
    )
    rec = dispatcher.dispatch("ALT-1", "slack", {"msg": "test"}, tenant_id="tenant-a")
    assert rec.status == "DLQ"
    assert rec.escalated is True
    assert escalated == ["ALT-1"]

    # New store instance reads back persisted DLQ record; tenant-b sees nothing.
    fresh_store = PostgresAlertDLQStore(session_factory=sf)
    a_dlq = fresh_store.list_by_status("tenant-a", status="DLQ")
    assert len(a_dlq) == 1
    assert a_dlq[0].alert_id == "ALT-1"
    assert a_dlq[0].escalated is True
    assert fresh_store.list_by_status("tenant-b", status="DLQ") == []


def test_f08_postgres_kyc_case_file_store_persists_and_isolates_tenants():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.kyc.orm_models import KYCCaseFileORM
    from app.kyc.service import KYCCaseFileRequest, build_kyc_case_file
    from app.kyc.store import PostgresKYCCaseFileStore

    engine = create_engine("sqlite:///:memory:")
    KYCCaseFileORM.__table__.create(bind=engine)
    sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    store = PostgresKYCCaseFileStore(session_factory=sf)

    case_a = build_kyc_case_file(
        "tenant-a",
        KYCCaseFileRequest(
            subject_ref="CUST-SYNTH-001",
            risk_tier="HIGH",
            decisions=[{"check": "vcip", "status": "pass"}],
            reviewer_id="analyst-1",
        ),
    )
    store.save("tenant-a", case_a)

    fresh = PostgresKYCCaseFileStore(session_factory=sf)
    loaded = fresh.get("tenant-a", case_a.case_id)
    assert loaded is not None
    assert loaded.case_id == case_a.case_id
    assert loaded.case_sha256 == case_a.case_sha256
    assert fresh.get("tenant-b", case_a.case_id) is None
    assert fresh.list_cases("tenant-b") == []
    assert len(fresh.list_cases("tenant-a")) == 1
