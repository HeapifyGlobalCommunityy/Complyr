from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

import app.auth_middleware as auth_middleware
from app.auth import AuthenticatedAPIKey


class FakeSession:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def make_client(monkeypatch, *, database_error=False):
    app = FastAPI()

    @app.middleware("http")
    async def key_auth(request, call_next):
        return await auth_middleware.authenticate_scoped_request(request, call_next)

    @app.get("/v1/compliance/remediate/health")
    def read_health(request: Request):
        return {
            "tenant_id": request.state.tenant_id,
            "applicability_company_id": request.state.applicability_company_id,
        }

    @app.post("/v1/compliance/remediate")
    def write_remediation(request: Request):
        return {"tenant_id": request.state.tenant_id}

    @app.get("/unclassified")
    def unclassified():
        return {"ok": True}

    principals = {
        "wrong-scope": AuthenticatedAPIKey(
            "key-1", "tenant-a", "profile-a", "read_only", ("documents:read",)
        ),
        "reader": AuthenticatedAPIKey(
            "key-2", "tenant-a", "profile-a", "read_only", ("remediation:read",)
        ),
        "writer": AuthenticatedAPIKey(
            "key-3", "tenant-a", "profile-a", "scoped", ("remediation:read", "remediation:write")
        ),
    }

    if database_error:
        def unavailable_session():
            raise SQLAlchemyError("database unavailable")
        monkeypatch.setattr(auth_middleware, "SessionLocal", unavailable_session)
    else:
        monkeypatch.setattr(auth_middleware, "SessionLocal", lambda: FakeSession())
        monkeypatch.setattr(
            auth_middleware,
            "authenticate_api_key",
            lambda _session, raw_key: principals.get(raw_key),
        )

    return TestClient(app)


def test_missing_invalid_and_wrong_scope_keys_are_rejected(monkeypatch):
    client = make_client(monkeypatch)

    assert client.get("/v1/compliance/remediate/health").status_code == 401
    assert client.get(
        "/v1/compliance/remediate/health",
        headers={"Authorization": "Bearer invalid"},
    ).status_code == 401
    assert client.get(
        "/v1/compliance/remediate/health",
        headers={"Authorization": "Bearer wrong-scope"},
    ).status_code == 403


def test_key_scopes_are_enforced_and_tenant_is_attached(monkeypatch):
    client = make_client(monkeypatch)

    read_response = client.get(
        "/v1/compliance/remediate/health",
        headers={"Authorization": "Bearer reader"},
    )
    assert read_response.status_code == 200
    assert read_response.json() == {
        "tenant_id": "tenant-a",
        "applicability_company_id": "profile-a",
    }

    assert client.post(
        "/v1/compliance/remediate",
        headers={"Authorization": "Bearer reader"},
    ).status_code == 403

    write_response = client.post(
        "/v1/compliance/remediate",
        headers={"Authorization": "Bearer writer"},
    )
    assert write_response.status_code == 200
    assert write_response.json() == {"tenant_id": "tenant-a"}


def test_unclassified_endpoint_fails_closed(monkeypatch):
    client = make_client(monkeypatch)
    response = client.get("/unclassified", headers={"Authorization": "Bearer reader"})
    assert response.status_code == 403


def test_auth_database_failure_returns_service_unavailable(monkeypatch):
    client = make_client(monkeypatch, database_error=True)
    response = client.get(
        "/v1/compliance/remediate/health",
        headers={"Authorization": "Bearer reader"},
    )
    assert response.status_code == 503


def test_api_docs_are_enabled_only_for_explicit_development_environment(monkeypatch):
    monkeypatch.delenv("COMPLYR_ENV", raising=False)
    assert auth_middleware.api_docs_enabled() is False

    monkeypatch.setenv("COMPLYR_ENV", "production")
    assert auth_middleware.api_docs_enabled() is False

    monkeypatch.setenv("COMPLYR_ENV", "development")
    assert auth_middleware.api_docs_enabled() is True
