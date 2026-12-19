"""Phase 7 tests: Unified Python SDK (8 methods) & responsive Console shell."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SDK_ROOT = str(Path(__file__).resolve().parents[1] / "sdk" / "python")
if SDK_ROOT not in sys.path:
    sys.path.insert(0, SDK_ROOT)

from complyr import ComplyrAPIError, ComplyrClient  # noqa: E402
from app.console.router import router as console_router  # noqa: E402


def _make_recording_client():
    recorded: list[tuple[str, str, str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, request.headers.get("authorization", ""), body))
        if request.url.path == "/v1/boom":
            return httpx.Response(403, json={"detail": "API key lacks required scope"})
        return httpx.Response(200, json={"ok": True, "path": request.url.path})

    client = ComplyrClient("https://api.complyr.test", "ck_test_123", transport=httpx.MockTransport(handler))
    return client, recorded


def test_python_sdk_all_eight_methods_and_auth_header():
    client, recorded = _make_recording_client()
    with client:
        assert client.watch()["ok"] is True
        assert client.sources()["ok"] is True
        assert client.check({"circular_id": "RBI-1"})["ok"] is True
        assert client.explain({"question": "What changed?"})["ok"] is True
        assert client.map("OBL-1")["ok"] is True
        assert client.remediate({"obligation_id": "OBL-1"})["ok"] is True
        assert client.approve_remediation("REM-1", {"decision": "APPROVED"})["ok"] is True
        assert client.evidence({"format": "zip"})["ok"] is True
        assert client.verify_evidence("EXP-1")["ok"] is True
        assert client.kyc().aml_scenarios()["ok"] is True
        assert client.kyc().check_vcip({"pan_verified": True})["ok"] is True
        assert client.vendor().list()["ok"] is True
        assert client.vendor().alerts()["ok"] is True
        assert client.vendor().risk("VND-1")["ok"] is True

    calls = [(m, p) for m, p, _, _ in recorded]
    assert calls == [
        ("POST", "/crawl"),
        ("GET", "/v1/regulations/sources"),
        ("POST", "/v1/compliance/check"),
        ("POST", "/v1/prag/reason"),
        ("GET", "/v1/graph/obligations/OBL-1/chain"),
        ("POST", "/v1/compliance/remediate"),
        ("POST", "/v1/compliance/remediate/REM-1/approve"),
        ("POST", "/v1/exports"),
        ("GET", "/v1/exports/EXP-1/verify"),
        ("GET", "/v1/kyc/aml/scenarios"),
        ("POST", "/v1/kyc/vcip/check"),
        ("GET", "/v1/vendors"),
        ("GET", "/v1/vendors/alerts"),
        ("GET", "/v1/vendors/VND-1/risk"),
    ]
    assert all(auth == "Bearer ck_test_123" for _, _, auth, _ in recorded)


def test_python_sdk_raises_structured_api_error():
    client, _ = _make_recording_client()
    with client, pytest.raises(ComplyrAPIError) as exc:
        client._request("GET", "/v1/boom")
    assert exc.value.status_code == 403
    assert "scope" in exc.value.message.lower()


def test_console_shell_serves_static_ui_without_secrets():
    app = FastAPI()
    app.include_router(console_router)
    res = TestClient(app).get("/console")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert res.headers.get("cache-control") == "no-store"
    html = res.text
    for label in ("Regulatory Radar", "Mobile Approvals", "Evidence Exports", "KYC / V-CIP / AML", "Continuous Vendor Risk"):
        assert label in html
    assert "sessionStorage" in html
    assert "innerHTML" not in html
    assert "ck_" not in html
