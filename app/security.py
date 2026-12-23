"""Shared security helpers: headers middleware, SSRF-safe URL validation, and bounded HTTP fetch."""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse

import httpx
from fastapi import Request

MAX_PDF_BYTES = int(os.getenv("MAX_PDF_BYTES", str(25 * 1024 * 1024)))  # 25 MiB default
ALLOWED_RBI_DOMAINS = frozenset({"rbi.org.in"})


def validate_source_url(
    url: str,
    *,
    allowed_domains: frozenset[str] | tuple[str, ...] | set[str],
    resolve_dns: bool = True,
) -> str:
    """Validate that ``url`` is HTTPS, targets one of ``allowed_domains`` on port 443,
    and (when ``resolve_dns=True``) resolves exclusively to global/public IP addresses.
    """
    if not url or not isinstance(url, str):
        raise ValueError("URL must be a non-empty string")
    if not allowed_domains:
        raise ValueError("allowed_domains must be non-empty")
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Only HTTPS URLs are permitted (got {parsed.scheme or 'none'})")
    if parsed.username or parsed.password:
        raise ValueError("Credentials in URLs are not permitted")
    host = (parsed.hostname or "").lower().rstrip(".")
    normalized_domains = {d.lower().lstrip(".").rstrip(".") for d in allowed_domains if d}
    if not host or not any(host == domain or host.endswith(f".{domain}") for domain in normalized_domains):
        raise ValueError(f"Host is not on the source allowlist: {host or 'empty'}")
    if parsed.port not in (None, 443):
        raise ValueError(f"Disallowed port: {parsed.port}")

    if resolve_dns:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        if not infos:
            raise ValueError(f"Could not resolve host: {host}")
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global:
                raise ValueError(f"Resolved to non-public IP {ip} for {host}")
    return url.strip()


def validate_rbi_url(url: str, *, resolve_dns: bool = True) -> str:
    """Validate that ``url`` is HTTPS, targets an allowlisted RBI domain on port 443,
    and (when ``resolve_dns=True``) resolves exclusively to global/public IP addresses.
    """
    return validate_source_url(url, allowed_domains=ALLOWED_RBI_DOMAINS, resolve_dns=resolve_dns)


def safe_fetch(
    client: httpx.Client,
    url: str,
    *,
    allowed_domains: tuple[str, ...] | frozenset[str] | None = None,
    max_bytes: int = MAX_PDF_BYTES,
    max_redirects: int = 3,
    resolve_dns: bool = True,
) -> tuple[bytes, httpx.Headers]:
    """Fetch an allowlisted source URL with per-hop SSRF validation and hard streaming size cap."""
    domains = allowed_domains if allowed_domains is not None else ALLOWED_RBI_DOMAINS
    current = validate_source_url(url, allowed_domains=domains, resolve_dns=resolve_dns)
    for _ in range(max_redirects + 1):
        with client.stream("GET", current, follow_redirects=False) as response:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("Redirect response missing Location header")
                current = validate_source_url(str(response.url.join(location)), allowed_domains=domains, resolve_dns=resolve_dns)
                continue
            response.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes(chunk_size=65536):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Response exceeded maximum allowed size ({max_bytes} bytes)")
                chunks.append(chunk)
            return b"".join(chunks), response.headers
    raise ValueError("Too many redirects while fetching RBI resource")


async def security_headers_middleware(request: Request, call_next):
    """Apply baseline OWASP security headers to every HTTP response."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    if os.getenv("COMPLYR_ENV", "production").strip().lower() == "production":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=63072000; includeSubDomains; preload"
        )
    return response
