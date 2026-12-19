import pytest

from app.authorization import DEFAULT_READ_SCOPES, SCOPE_CATALOG, required_scope_for_request


@pytest.mark.parametrize(
    ("path", "method", "expected"),
    [
        ("/documents", "GET", "documents:read"),
        ("/documents/12/versions", "GET", "documents:read"),
        ("/search", "GET", "documents:read"),
        ("/quality-review", "GET", "documents:read"),
        ("/crawl", "POST", "ingestion:write"),
        ("/failures", "GET", "ingestion:read"),
        ("/failures/12/retry", "POST", "ingestion:write"),
        ("/pipeline/runs", "GET", "pipeline:read"),
        ("/pipeline/trigger", "POST", "pipeline:write"),
        ("/diff/jobs", "GET", "diff:read"),
        ("/diff/compare", "POST", "diff:write"),
        ("/v1/verifications/VER-1", "GET", "verification:read"),
        ("/v1/verify", "POST", "verification:write"),
        ("/v1/regulations", "GET", "ingestion:read"),
        ("/v1/regulations/ingestions", "POST", "ingestion:write"),
        ("/v1/regulations/ingestions/job-1", "GET", "ingestion:read"),
        ("/v1/jobs/job-1", "GET", "pipeline:read"),
        ("/v1/compliance/check", "POST", "applicability:write"),
        ("/v1/compliance/checks", "GET", "applicability:read"),
        ("/v1/compliance/remediate/health", "GET", "remediation:read"),
        ("/v1/compliance/remediate", "GET", "remediation:read"),
        ("/v1/compliance/remediate", "POST", "remediation:write"),
        ("/v1/compliance/remediate/REM-1", "GET", "remediation:read"),
        ("/v1/compliance/remediate/REM-1/approve", "POST", "remediation:write"),
        ("/v1/compliance/remediate/REM-1/dossier", "GET", "remediation:read"),
        ("/v1/compliance/remediate/REM-1/dispatch", "POST", "remediation:write"),
        ("/v1/compliance/remediate/REM-1/actions", "GET", "remediation:read"),
        ("/v1/compliance/remediate/REM-1/actions/ACT-1", "PATCH", "remediation:write"),
        ("/v1/compliance/remediate/REM-1/evidence", "POST", "remediation:write"),
        ("/v1/compliance/remediate/REM-1/evidence", "GET", "remediation:read"),
        ("/v1/compliance/remediate/REM-1/evidence/EVID-1/verify", "POST", "remediation:write"),
        ("/v1/compliance/remediate/REM-1/close", "POST", "remediation:write"),
        ("/v1/orchestration/runs/run-1", "GET", "orchestration:read"),
        ("/v1/orchestration/assessments", "POST", "orchestration:write"),
        ("/v1/graph/nodes", "GET", "graph:read"),
        ("/v1/graph/nodes", "POST", "graph:write"),
        ("/v1/graph/edges", "POST", "graph:write"),
        ("/v1/graph/obligations/OBL-1/chain", "GET", "graph:read"),
        ("/v1/fabric/snapshot", "GET", "graph:read"),
        ("/v1/fabric/policies", "POST", "graph:write"),
        ("/v1/fabric/vendors", "GET", "graph:read"),
        ("/v1/fabric/consents", "POST", "graph:write"),
        ("/v1/fabric/data-flows", "POST", "graph:write"),
        ("/v1/fabric/tickets/TCK-1", "PATCH", "graph:write"),
        ("/v1/fabric/approvals", "POST", "graph:write"),
        ("/v1/prag/redact", "POST", "prag:write"),
        ("/v1/prag/retrieve", "POST", "prag:write"),
        ("/v1/prag/reason", "POST", "prag:write"),
        ("/v1/exports", "POST", "exports:write"),
        ("/v1/exports", "GET", "exports:read"),
        ("/v1/exports/EXP-1/verify", "GET", "exports:read"),
        ("/v1/exports/EXP-1/download", "GET", "exports:read"),
        ("/v1/kyc/vcip/check", "POST", "kyc:write"),
        ("/v1/kyc/aml/scenarios", "GET", "kyc:read"),
        ("/v1/kyc/case-files", "POST", "kyc:write"),
        ("/v1/vendors", "GET", "vendor:read"),
        ("/v1/vendors/alerts", "GET", "vendor:read"),
        ("/v1/vendors/VND-1/risk", "GET", "vendor:read"),
    ],
)
def test_route_scope_policy(path, method, expected):
    assert required_scope_for_request(path, method) == expected


def test_default_scopes_are_read_only_and_valid():
    assert DEFAULT_READ_SCOPES
    assert set(DEFAULT_READ_SCOPES) <= SCOPE_CATALOG
    assert all(scope.endswith(":read") for scope in DEFAULT_READ_SCOPES)


def test_unclassified_routes_fail_closed_and_auth_introspection_is_special():
    assert required_scope_for_request("/unclassified", "GET") is None
    assert required_scope_for_request("/internal/auth/me", "GET") == ""
