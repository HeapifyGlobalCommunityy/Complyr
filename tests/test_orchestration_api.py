from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from orchestration.api import router
from orchestration.service import OrchestrationService


def make_client(tmp_path, tenant_id="tenant-a", scopes=None):
    app = FastAPI()
    service = OrchestrationService(tmp_path)
    app.state.orchestration_service = service
    @app.middleware("http")
    async def authenticated_test_tenant(request: Request, call_next):
        # Authentication is tested separately through the real auth middleware.
        request.state.tenant_id = tenant_id
        request.state.scopes = (scopes if scopes is not None else
                                {"orchestration:read", "orchestration:write", "ingestion:write"})
        return await call_next(request)
    app.include_router(router)
    return TestClient(app), service


def test_dispatch_reads_and_retries_are_tenant_scoped(tmp_path):
    client, service = make_client(tmp_path)
    try:
        for tenant in ("tenant-a", "tenant-b"):
            service.store.enqueue_dispatch({"event_id": "shared"},
                                           {"profile": {"id": tenant}, "regulation": None})
        response = client.get("/v1/orchestration/events/shared/dispatch")
        assert response.status_code == 200
        assert [row["tenant_id"] for row in response.json()] == ["tenant-a"]
        response = client.post("/v1/orchestration/events/shared/dispatch/retry")
        assert response.status_code == 200
        assert [row["tenant_id"] for row in response.json()] == ["tenant-a"]
        other = service.dispatch_status("shared", "tenant-b")
        assert other[0]["attempts"] == 0
        assert other[0]["status"] == "PENDING"
    finally:
        service.close()


def test_router_requires_authenticated_tenant_and_initialized_service():
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/v1/orchestration/runs").status_code == 401


def test_main_application_has_unique_routes_and_no_reference_platform():
    from app.main import app

    routes = [(route.path, method) for route in app.routes
              for method in (getattr(route, "methods", None) or ())]
    assert len(routes) == len(set(routes))
    assert all(not route.endpoint.__module__.startswith("platform_core")
               for route in app.routes if hasattr(route, "endpoint"))


def test_regulatory_api_uses_injected_service_and_reports_contract_mode(tmp_path):
    client, service = make_client(tmp_path)
    try:
        response = client.post("/v1/orchestration/regulatory", headers={"Authorization": "Bearer test-token"}, json={
            "document": {"document_id": "api-doc", "version_id": "v2", "title": "Directions",
                         "content_hash": "new", "artifact_ref": "artifact://api/v2",
                         "semantic_changes": [{"new_text_span": "shall retain evidence",
                                               "citation": "rbi:api-doc#1", "requires_human_review": False}]},
            "previous_document": {"document_id": "api-doc", "version_id": "v1", "content_hash": "old",
                                  "artifact_ref": "artifact://api/v1"},
        })
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "COMPLETED"
        assert body["ingestion"]["integration_mode"] == "contract_input"
        assert body["verification"]["verification_mode"] == "contract_input"
    finally:
        service.close()


def test_assessment_api_enforces_tenant_header(tmp_path):
    client, service = make_client(tmp_path, tenant_id="tenant-b")
    try:
        response = client.post("/v1/orchestration/assessments", headers={
            "Authorization": "Bearer test-token", "X-Tenant-ID": "tenant-b"
        }, json={"tenant_id": "tenant-a", "event": {"event_id": "e1"},
                 "profile": {"id": "tenant-a"}, "regulation": {}})
        assert response.status_code == 403
    finally:
        service.close()


def test_global_regulatory_operator_routes_do_not_widen_tenant_access(tmp_path):
    scopes = {"orchestration:read", "orchestration:write"}
    client, service = make_client(tmp_path, scopes=scopes)
    try:
        body = {"document": {"document_id": "synthetic-contract", "version_id": "v2",
            "title": "Synthetic API routing test", "content_hash": "operator-test",
            "artifact_ref": "artifact://synthetic", "semantic_changes": [{
                "new_text_span": "Synthetic test clause", "citation": "synthetic:clause",
                "requires_human_review": True}]}}
        assert client.post("/v1/orchestration/regulatory", json=body).status_code == 403
        assert client.get("/v1/orchestration/regulatory/runs").status_code == 403
        paused = service.start_regulatory(body["document"])
        workflow = paused["workflow_id"]
        path = "/v1/orchestration/regulatory/runs/" + workflow
        approval = {"decision": "APPROVED", "reviewer_id": "synthetic-operator",
                    "reviewer_role": "HEAD_OF_COMPLIANCE"}
        for suffix in ("", "/history"):
            assert client.get(path + suffix, headers={"X-Tenant-ID": ""}).status_code == 403
        for suffix in ("/resume", "/retry"):
            assert client.post(path + suffix, json=approval).status_code == 403
        # The ordinary tenant API continues to hide global records.
        assert client.get("/v1/orchestration/runs/" + workflow).status_code == 404
        assert client.get("/v1/orchestration/runs").json()["count"] == 0

        scopes.add("ingestion:write")  # Explicit test operator capability.
        assert client.get(path).json()["status"] == "PAUSED"
        assert client.get("/v1/orchestration/regulatory/runs?status=PAUSED").json()["count"] == 1
        history = client.get(path + "/history")
        assert history.status_code == 200 and history.json()
        assert client.post(path + "/resume", json=approval).json()["status"] == "COMPLETED"
        assert client.post(path + "/resume", json=approval).status_code == 409
        assert client.post(path + "/retry").status_code == 422

        service.store.create_run("tenant-private", "assessment", "tenant-a", "private", initial_state={})
        for suffix in ("", "/history"):
            assert client.get("/v1/orchestration/regulatory/runs/tenant-private" + suffix).status_code == 404
        for suffix in ("/resume", "/retry"):
            assert client.post("/v1/orchestration/regulatory/runs/tenant-private" + suffix,
                               json=approval).status_code == 404
    finally:
        service.close()


def test_operator_requires_both_scopes_through_real_key_auth(tmp_path, monkeypatch):
    from sqlalchemy import JSON, create_engine
    from sqlalchemy.orm import sessionmaker
    from app import auth_middleware
    from app.auth import create_tenant_key
    from app.models import APIKey, TenantOrganization

    # Real key issuance, hashing, database lookup and request middleware on an
    # isolated SQLite auth store; no test identity middleware on this app.
    monkeypatch.setattr(APIKey.__table__.c.scopes, "type", JSON())
    engine = create_engine("sqlite:///" + str(tmp_path / "operator-auth.sqlite3"))
    for table in (TenantOrganization.__table__, APIKey.__table__):
        table.create(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    key_scopes = {
        "tenant": ["orchestration:read", "orchestration:write"],
        "ingestion-only": ["ingestion:write"],
        "operator-reader": ["ingestion:write", "orchestration:read"],
        "operator-writer": ["ingestion:write", "orchestration:write"],
    }
    with factory() as session:
        keys = {name: create_tenant_key(session, tenant_id="synthetic-operator", tenant_name="Synthetic auth test",
                                       key_name=name, scopes=scopes) for name, scopes in key_scopes.items()}
    monkeypatch.setattr(auth_middleware, "SessionLocal", factory)
    service = OrchestrationService(tmp_path / "workflow")
    app = FastAPI()
    app.state.orchestration_service = service
    app.middleware("http")(auth_middleware.authenticate_scoped_request)
    app.include_router(router)
    try:
        with TestClient(app) as client:
            path = "/v1/orchestration/regulatory/runs"
            assert client.get(path).status_code == 401
            for key in ("tenant", "ingestion-only"):
                assert client.get(path, headers={"Authorization": "Bearer " + keys[key],
                                                "X-Tenant-ID": "__canonical__"}).status_code == 403
            read_headers = {"Authorization": "Bearer " + keys["operator-reader"]}
            assert client.get(path, headers=read_headers).status_code == 200
            body = {"document": {"document_id": "synthetic", "version_id": "v1", "title": "Synthetic test",
                    "content_hash": "synthetic-auth-test", "artifact_ref": "artifact://synthetic"}}
            assert client.post("/v1/orchestration/regulatory", json=body, headers=read_headers).status_code == 403
            write_headers = {"Authorization": "Bearer " + keys["operator-writer"]}
            assert client.get(path, headers=write_headers).status_code == 403
            assert client.post("/v1/orchestration/regulatory", json=body, headers=write_headers).status_code == 200
    finally:
        service.close()
        engine.dispose()
