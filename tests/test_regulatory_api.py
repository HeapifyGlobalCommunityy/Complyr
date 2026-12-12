import asyncio
from datetime import date

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from compliance.router import router as compliance_router
from regulatory.job_manager import InMemoryJobManager
from regulatory.models import Regulation, RegulationType
from regulatory.repositories import (
    InMemoryAssessmentRepo,
    InMemoryAuditRepo,
    InMemoryJobRepo,
    InMemoryProfileRepo,
    InMemoryRegulationRepo,
)
from regulatory.router import router as regulatory_router
from regulatory.models import JobType


class StubIngestion:
    def ingest_source_id(self, tenant_id, source_id):
        return Regulation(id=f"reg-{source_id}", title="Sample", document_type=RegulationType.circular,
                          source="fixture", content_hash="c" * 64, version=1)

    def ingest_url(self, tenant_id, source_url):
        return self.ingest_source_id(tenant_id, "url")

    def ingest_bytes(self, tenant_id, content, **kwargs):
        return self.ingest_source_id(tenant_id, "upload")


def make_app():
    app = FastAPI()
    app.include_router(regulatory_router)
    app.include_router(compliance_router)
    app.state.regulation_repo = InMemoryRegulationRepo()
    app.state.ingestion_jobs = InMemoryJobRepo()
    app.state.audit_repo = InMemoryAuditRepo()
    app.state.ingestion_service = StubIngestion()
    app.state.job_manager = InMemoryJobManager()
    app.state.assessment_repo = InMemoryAssessmentRepo()
    app.state.profile_repo = InMemoryProfileRepo()

    class StubCompliance:
        async def check(self, tenant_id, body):
            return type("Result", (), {"model_dump": lambda self, **kwargs: {"check_id": "check-test"}})()

    app.state.compliance_service = StubCompliance()

    @app.middleware("http")
    async def tenant(request: Request, call_next):
        request.state.tenant_id = request.headers.get("X-Tenant-ID", "tenant-a")
        return await call_next(request)

    return app


def test_ingestion_idempotency_and_tenant_scoped_job_reads():
    app = make_app()
    client = TestClient(app)
    headers = {"X-Tenant-ID": "tenant-a", "Idempotency-Key": "request-1"}
    first = client.post("/v1/regulations/ingestions", json={"source_id": "10"}, headers=headers)
    second = client.post("/v1/regulations/ingestions", json={"source_id": "10"}, headers=headers)
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert len(app.state.audit_repo.list_events("tenant-a")) == 2
    job_id = first.json()["job_id"]
    assert client.get(f"/v1/jobs/{job_id}", headers=headers).status_code == 200
    assert client.get(f"/v1/jobs/{job_id}", headers={"X-Tenant-ID": "tenant-b"}).status_code == 404


def test_regulation_and_compliance_result_reads_are_tenant_scoped():
    app = make_app()
    app.state.regulation_repo.save_regulation("tenant-a", Regulation(
        id="reg-a", title="Tenant A regulation", document_type=RegulationType.circular,
        source="fixture", content_hash="d" * 64, version=1,
    ))
    app.state.assessment_repo.save("tenant-a", {"check_id": "check-a", "status": "AT_RISK",
        "human_review_required": True, "created_at": "2026-01-01T00:00:00+00:00",
        "product": "loan", "journey": "onboarding", "verification": {"verdict": "verified"}})
    client = TestClient(app)
    assert client.get("/v1/regulations/reg-a", headers={"X-Tenant-ID": "tenant-b"}).status_code == 404
    assert client.get("/v1/compliance/checks/check-a", headers={"X-Tenant-ID": "tenant-b"}).status_code == 404
    assert client.get("/v1/compliance/checks/check-a/verification",
                      headers={"X-Tenant-ID": "tenant-a"}).json()["verdict"] == "verified"


def test_generic_job_manager_completes_and_scopes_results():
    manager = InMemoryJobManager()

    async def run():
        async def handler(job):
            job.current_stage = "done"
            return "check-1"

        job = await manager.submit("tenant-a", JobType.compliance_check, handler)
        completed = await manager.run_pending(job.job_id)
        assert completed.status.value == "succeeded"
        assert completed.result_id == "check-1"
        assert manager.get("tenant-b", job.job_id) is None

    asyncio.run(run())


def test_sync_and_async_check_routes_return_their_contract_status_codes():
    client = TestClient(make_app())
    body = {"product": "personal_loan_dla", "journey": "onboarding",
            "data_elements": [], "customer_type": "retail", "nbfc_layer": "middle_layer"}
    sync = client.post("/v1/compliance/check", json=body)
    queued = client.post("/v1/compliance/check?async=true", json=body)
    assert sync.status_code == 200 and sync.json()["check_id"] == "check-test"
    assert queued.status_code == 202 and queued.json()["status"] == "queued"


def test_openapi_lists_every_new_route_and_ingestion_upload_format():
    client = TestClient(make_app())
    spec = client.get("/openapi.json").json()
    expected = {
        "/v1/regulations/ingestions", "/v1/regulations/ingestions/{job_id}",
        "/v1/regulations", "/v1/regulations/{regulation_id}",
        "/v1/regulations/{regulation_id}/clauses", "/v1/compliance/check",
        "/v1/compliance/checks", "/v1/compliance/checks/{check_id}",
        "/v1/compliance/checks/{check_id}/verification", "/v1/jobs/{job_id}",
    }
    assert expected.issubset(spec["paths"])
    content = spec["paths"]["/v1/regulations/ingestions"]["post"]["requestBody"]["content"]
    assert "application/json" in content and "application/pdf" in content
    assert "ComplianceCheckRequest" in spec["paths"]["/v1/compliance/check"]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
