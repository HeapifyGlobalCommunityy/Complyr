"""Live connectivity & SSRF-validation smoke checker for opt-in regulatory sources.

Usage (on a networked host):
    python scripts/verify_feeds.py
"""
from __future__ import annotations

import httpx

from app.security import safe_fetch, validate_source_url
from app.sources import REGULATORY_SOURCES


def main() -> int:
    opt_in = [s for s in REGULATORY_SOURCES if not s.enabled]
    print(f"Checking {len(opt_in)} opt-in regulatory sources...")
    failures = 0
    with httpx.Client(timeout=15.0, follow_redirects=False) as client:
        for src in opt_in:
            try:
                validate_source_url(src.url, allowed_domains=src.allowed_domains, resolve_dns=True)
                body, headers = safe_fetch(client, src.url, allowed_domains=src.allowed_domains, max_bytes=2 * 1024 * 1024)
                ctype = headers.get("content-type", "unknown")
                print(f"OK   {src.name:28s} bytes={len(body):7d} content-type={ctype}")
            except Exception as exc:
                failures += 1
                print(f"FAIL {src.name:28s} error={exc}")
    print(f"Done. failures={failures}/{len(opt_in)}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
