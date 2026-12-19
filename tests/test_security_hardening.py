"""Security hardening regression tests (SSRF, PDF/storage integrity, headers, Celery)."""
from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.security import safe_fetch, security_headers_middleware, validate_rbi_url
from app.storage import put_pdf, read_pdf


# ==============================================================================
# SSRF & URL Allowlist Tests
# ==============================================================================


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://rbi.org.in/notifications_rss.xml",         # plain HTTP rejected
        "https://evil.example.com/fake.pdf",               # non-RBI host rejected
        "https://rbi.org.in.evil.com/fake.pdf",            # suffix spoof rejected
        "https://user:pass@rbi.org.in/secret.pdf",         # embedded credentials rejected
        "https://rbi.org.in:8443/internal",                # non-443 port rejected
        "javascript:alert(1)",                             # non-HTTP scheme rejected
        "file:///etc/passwd",                              # file scheme rejected
    ],
)
def test_validate_rbi_url_rejects_unsafe_urls(bad_url):
    with pytest.raises(ValueError):
        validate_rbi_url(bad_url, resolve_dns=False)


def test_validate_rbi_url_accepts_official_https():
    assert validate_rbi_url("https://rbidocs.rbi.org.in/rdocs/content/pdfs/test.pdf", resolve_dns=False)
    assert validate_rbi_url("https://rbi.org.in/notifications_rss.xml", resolve_dns=False)


def test_validate_rbi_url_blocks_private_dns_resolution():
    fake_addrinfo = [(2, 1, 6, "", ("169.254.169.254", 443))]
    with patch("app.security.socket.getaddrinfo", return_value=fake_addrinfo):
        with pytest.raises(ValueError, match="non-public IP"):
            validate_rbi_url("https://rbi.org.in/test.pdf", resolve_dns=True)


def test_safe_fetch_blocks_redirect_to_internal_host():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="HTTPS"):
            safe_fetch(client, "https://rbi.org.in/start.pdf", resolve_dns=False)


def test_safe_fetch_enforces_max_bytes():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"A" * 2048)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="maximum allowed size"):
            safe_fetch(client, "https://rbi.org.in/huge.pdf", max_bytes=1024, resolve_dns=False)


# ==============================================================================
# Storage Atomic Write-Once & Integrity Verification Tests
# ==============================================================================


def test_storage_atomic_write_once_and_sha256_verification(tmp_path: Path, monkeypatch):
    from app import storage

    monkeypatch.setattr(storage.settings, "document_storage_dir", str(tmp_path))
    data = b"%PDF-1.4 sample content"
    digest = put_pdf("rbi/1/doc.pdf", data)
    assert digest == hashlib.sha256(data).hexdigest()

    # Re-writing identical content is idempotent
    assert put_pdf("rbi/1/doc.pdf", data) == digest

    # Overwriting with DIFFERENT content is rejected
    with pytest.raises(ValueError, match="immutable PDF"):
        put_pdf("rbi/1/doc.pdf", b"%PDF-1.4 tampered content")

    # Reading with matching SHA-256 succeeds
    assert read_pdf("rbi/1/doc.pdf", expected_sha256=digest) == data

    # Reading with mismatched SHA-256 fails
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        read_pdf("rbi/1/doc.pdf", expected_sha256="0" * 64)

    # Path traversal rejected
    with pytest.raises(ValueError, match="Invalid document storage path"):
        put_pdf("../../escape.pdf", data)


# ==============================================================================
# Security Headers Middleware Test
# ==============================================================================


def test_security_headers_middleware(monkeypatch):
    monkeypatch.setenv("COMPLYR_ENV", "production")
    app = FastAPI()
    app.middleware("http")(security_headers_middleware)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert "max-age=63072000" in resp.headers["Strict-Transport-Security"]
    assert "frame-ancestors 'none'" in resp.headers["Content-Security-Policy"]
