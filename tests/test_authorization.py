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
