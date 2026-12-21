"""Scope catalog and route-to-scope policy for the public API."""

from __future__ import annotations


SCOPE_CATALOG = frozenset({
    "documents:read", "documents:write",
    "ingestion:read", "ingestion:write",
    "pipeline:read", "pipeline:write",
    "diff:read", "diff:write",
    "verification:read", "verification:write",
    "remediation:read", "remediation:write",
    "orchestration:read", "orchestration:write",
    "applicability:read", "applicability:write",
    "graph:read", "graph:write",
    "prag:read", "prag:write",
    "exports:read", "exports:write",
    "kyc:read", "kyc:write",
    "vendor:read", "vendor:write",
    "market_standard:read", "market_standard:write",
    "assurance:read", "assurance:write",
    "sovereign:read", "sovereign:write",
    "connectors:read", "connectors:write",
    "shadow_run:read", "shadow_run:write",
})

DEFAULT_READ_SCOPES = tuple(sorted(scope for scope in SCOPE_CATALOG if scope.endswith(":read")))


def required_scope_for_request(path: str, method: str) -> str | None:
    """Return the required scope; ``None`` means the endpoint is unclassified."""
    if path == "/internal/auth/me":
        # The sidecar uses this endpoint to resolve any valid API key; it
        # returns scopes for the sidecar to enforce on the original request.
        return ""

    if path == "/crawl" or path == "/failures" or path.startswith("/failures/"):
        domain = "ingestion"
    elif path in {"/documents", "/search", "/quality-review"} or path.startswith("/documents/"):
        domain = "documents"
    elif path == "/pipeline" or path.startswith("/pipeline/"):
        domain = "pipeline"
    elif path == "/diff" or path.startswith("/diff/"):
        domain = "diff"
    elif path == "/v1" or path.startswith("/v1/"):
        if path == "/v1/orchestration" or path.startswith("/v1/orchestration/"):
            domain = "orchestration"
        elif path == "/v1/regulations" or path.startswith("/v1/regulations/"):
            domain = "ingestion"
        elif path == "/v1/jobs" or path.startswith("/v1/jobs/"):
            # Generic job status covers ingestion and on-demand assessment jobs.
            domain = "pipeline"
        elif path == "/v1/verify" or path.startswith("/v1/verify/") or path.startswith("/v1/verifications/"):
            domain = "verification"
        elif path == "/v1/compliance/remediate" or path.startswith("/v1/compliance/remediate/"):
            domain = "remediation"
        elif path == "/v1/compliance" or path.startswith("/v1/compliance/"):
            domain = "applicability"
        elif path in {"/v1/graph", "/v1/fabric", "/v1/atlas"} or path.startswith(("/v1/graph/", "/v1/fabric/", "/v1/atlas/")):
            domain = "graph"
        elif path == "/v1/prag" or path.startswith("/v1/prag/"):
            domain = "prag"
        elif path == "/v1/exports" or path.startswith("/v1/exports/"):
            domain = "exports"
        elif path == "/v1/kyc" or path.startswith("/v1/kyc/"):
            domain = "kyc"
        elif path == "/v1/vendors" or path.startswith("/v1/vendors/"):
            domain = "vendor"
        elif path == "/v1/market-standard" or path.startswith("/v1/market-standard/"):
            domain = "market_standard"
        elif path == "/v1/assurance" or path.startswith("/v1/assurance/"):
            domain = "assurance"
        elif path == "/v1/sovereign" or path.startswith("/v1/sovereign/"):
            domain = "sovereign"
        elif path == "/v1/connectors" or path.startswith("/v1/connectors/"):
            domain = "connectors"
        elif path == "/v1/shadow-run" or path.startswith("/v1/shadow-run/"):
            domain = "shadow_run"
        else:
            return None
    else:
        return None

    access = "read" if method in {"GET", "HEAD"} else "write"
    return f"{domain}:{access}"
