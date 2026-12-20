from pathlib import Path

import httpx
import pytest

from orchestration.decision_gate import ChoiceQuestion, JevDecisionGate
from orchestration.registry import AGENTS, validate_registry
from orchestration.service import OrchestrationService


def regulation(*, unknown=False):
    return {
        "id": "RBI-DL-1", "circular_number": "RBI/2026/1", "title": "Digital Lending Directions",
        "issue_date": "2026-01-01", "effective_date": "2026-02-01", "summary": "LSP controls",
        "source_url": "https://rbi.org.in/example", "document_scope_criteria": {"target_layers": ["NBFC-ML"]},
        "clauses": [{"clause_id": "DL-7.2", "clause_number": "7.2", "heading": "LSP controls",
                     "text": "The regulated entity shall maintain evidence of LSP due diligence.",
                     "criteria": {"requires_lsp_usage": True if not unknown else None, "relevant_products": ["personal_loan"]},
                     "affected_business_areas": ["VENDORS_AND_LSPS"], "default_severity": "HIGH",
                     "recommended_action_templates": ["Update LSP due diligence control"]}],
    }


def profile(tenant="tenant-a", *, applicable=True):
    return {"id": tenant, "name": tenant, "layer": "NBFC-ML" if applicable else "NBFC-BL",
            "is_deposit_taking": False, "asset_size_cr": 5000, "products_offered": ["personal_loan"],
            "digital_lending_enabled": True, "uses_lending_service_providers": True,
            "customer_types": ["retail"], "geographies": ["pan_india"], "business_activities": ["loan_disbursal"]}


def event():
    return {"event_id": "rce-1", "citations": ["rbi:RBI-DL-1#DL-7.2"], "changes": [{"citation": "rbi:RBI-DL-1#DL-7.2"}]}


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    return OrchestrationService(tmp_path)


def test_jev_gate_uses_typed_choice_and_logs_model():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(200, json={"model": "jev-test", "answers": {"route": {
            "type": "choice", "choice": "HUMAN_REVIEW", "confidence": 0.93,
            "probabilities": {"HUMAN_REVIEW": 0.93, "REQUEST_EVIDENCE": 0.07}}},
            "usage": {"input_tokens": 12, "output_tokens": 1}})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = JevDecisionGate(api_key="test-key", client=client).decide(
        gate="test", state={"risk": "high"}, questions={"route": ChoiceQuestion(
            "Choose safe route", {"HUMAN_REVIEW": "human", "REQUEST_EVIDENCE": "evidence"}, 0.85)},
        fallbacks={"route": "HUMAN_REVIEW"})
    assert result["provider"] == "typesafe_jev"
    assert result["model"] == "jev-test"
    assert result["decisions"]["route"]["choice"] == "HUMAN_REVIEW"


def test_jev_gate_low_confidence_fails_safe():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
        "model": "jev-test", "answers": {"route": {"choice": "REQUEST_EVIDENCE", "confidence": 0.4}}})))
    result = JevDecisionGate(api_key="test-key", client=client).decide(
        gate="test", state={}, questions={"route": ChoiceQuestion(
            "Choose", {"HUMAN_REVIEW": "human", "REQUEST_EVIDENCE": "evidence"}, 0.85)},
        fallbacks={"route": "HUMAN_REVIEW"})
    assert result["requires_review"] is True
    assert result["decisions"]["route"]["choice"] == "HUMAN_REVIEW"


def test_all_eight_agents_registered():
    validate_registry()
    assert len(AGENTS) == 8
    assert {agent.graph for agent in AGENTS} <= {"regulatory", "assessment", "both"}


def test_graph_a_verified_event_and_idempotency(service):
    doc = {"document_id": "doc-1", "version_id": "v2", "title": "Directions", "content_hash": "new",
           "artifact_ref": "artifact://reg/v2", "source_url": "https://rbi.org.in/x",
           "semantic_changes": [{"new_text_span": "shall maintain evidence", "citation": "rbi:doc-1#7.2", "requires_human_review": False}]}
    old = {"document_id": "doc-1", "version_id": "v1", "content_hash": "old", "artifact_ref": "artifact://reg/v1"}
    first = service.start_regulatory(doc, old)
    assert first["status"] == "COMPLETED"
    assert first["verified_change_event"]["artifact_ref"] == "artifact://reg/v2"
    duplicate = service.start_regulatory(doc, old)
    assert duplicate["workflow_id"] == first["workflow_id"]


def test_graph_a_invalid_document_fails_closed(service):
    result = service.start_regulatory({"document_id": "x", "valid": False})
    assert result["status"] == "FAILED"
    assert result["error"]["stage"] == "ingestion"


def test_graph_b_not_applicable_closes(service):
    result = service.start_assessment("tenant-a", event(), profile(applicable=False), regulation())
    assert result["status"] == "CLOSED_NOT_APPLICABLE"
    assert "remediation" not in result


def test_graph_b_interrupt_resume_and_plan_not_closure(service):
    paused = service.start_assessment("tenant-a", event(), profile(), regulation())
    assert "__interrupt__" in paused
    workflow_id = paused["workflow_id"]
    approved_verification = service.resume(workflow_id, {"decision": "APPROVED", "reviewer_id": "u1",
        "reviewer_role": "Compliance", "authenticated": True}, "tenant-a")
    assert "__interrupt__" in approved_verification
    approved_plan = service.resume(workflow_id, {"decision": "APPROVED", "reviewer_id": "u2",
        "reviewer_role": "CRO", "authenticated": True}, "tenant-a")
    assert approved_plan["status"] == "PLAN_APPROVED"
    assert approved_plan["closure"]["verified_closure"] is False
    assert approved_plan["closure"]["implementation_status"] == "NOT_STARTED"
    assert len(approved_plan["closure"]["manifest_hash"]) == 64
    assert approved_plan["closure"]["agent_version"] == "orchestration.audit/1.0"


def test_rejected_plan_is_not_authorized(service):
    paused = service.start_assessment("tenant-a", event(), profile(), regulation())
    step2 = service.resume(paused["workflow_id"], {"decision": "APPROVED", "reviewer_id": "u1", "reviewer_role": "Compliance", "authenticated": True}, "tenant-a")
    rejected = service.resume(paused["workflow_id"], {"decision": "REJECTED", "reviewer_id": "u2", "reviewer_role": "CRO", "authenticated": True}, "tenant-a")
    assert rejected["status"] == "PLAN_REJECTED"
    assert "closure" not in rejected


def test_tenant_isolation_and_auth(service):
    with pytest.raises(PermissionError): service.start_assessment("tenant-b", event(), profile("tenant-a"), regulation())
    paused = service.start_assessment("tenant-a", event(), profile(), regulation())
    assert service.status(paused["workflow_id"], "tenant-b") is None
    with pytest.raises(PermissionError): service.resume(paused["workflow_id"], {"decision": "APPROVED", "reviewer_id": "u", "reviewer_role": "CRO", "authenticated": False}, "tenant-a")


def test_dispatch_partial_failure(service):
    results = service.dispatch(event(), [profile("tenant-a"), profile("tenant-b")], {"tenant-a": regulation()})
    assert "result" in results[0]
    assert results[1]["error"]["type"] == "KeyError"


def test_list_runs_filtering_and_tenant_isolation(service):
    paused = service.start_assessment("tenant-a", event(), profile("tenant-a"), regulation())
    closed = service.start_assessment("tenant-b", {"event_id": "rce-2", "citations": []}, profile("tenant-b", applicable=False), regulation())
    assert paused["workflow_id"] != closed["workflow_id"]

    tenant_a_runs = service.list_runs(tenant_id="tenant-a", graph="assessment")
    assert len(tenant_a_runs) == 1
    assert tenant_a_runs[0]["workflow_id"] == paused["workflow_id"]
    assert tenant_a_runs[0]["progress"]["is_paused"] is True
    assert tenant_a_runs[0]["progress"]["interrupt_kind"] == "IMPACT_VERIFICATION_REVIEW"

    closed_runs = service.list_runs(tenant_id="tenant-b", status="CLOSED_NOT_APPLICABLE")
    assert len(closed_runs) == 1
    assert "applicability" in closed_runs[0]["progress"]["completed_stages"]


def test_unhandled_graph_crash_marks_run_failed(service, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("checkpointer timeout")

    monkeypatch.setattr(service.regulatory_graph, "invoke", boom)
    doc = {"document_id": "doc-crash", "version_id": "v1", "title": "Crash Doc", "content_hash": "h-crash",
           "artifact_ref": "artifact://reg/crash"}
    with pytest.raises(RuntimeError, match="checkpointer timeout"):
        service.start_regulatory(doc)

    runs = service.list_runs(graph="regulatory", status="FAILED")
    assert len(runs) == 1
    assert runs[0]["progress"]["current_stage"] == "orchestration"
    assert runs[0]["progress"]["error"]["retryable"] is True


def test_retry_recovers_failed_run_and_rejects_completed(service, monkeypatch):
    original_invoke = service.regulatory_graph.invoke
    calls = {"n": 0}

    def flaky_invoke(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient graph failure")
        return original_invoke(*args, **kwargs)

    monkeypatch.setattr(service.regulatory_graph, "invoke", flaky_invoke)
    doc = {"document_id": "doc-retry", "version_id": "v2", "title": "Retry Doc", "content_hash": "h-retry",
           "artifact_ref": "artifact://reg/retry",
           "semantic_changes": [{"new_text_span": "shall report", "citation": "rbi:doc-retry#1", "requires_human_review": False}]}
    old = {"document_id": "doc-retry", "version_id": "v1", "content_hash": "h-old", "artifact_ref": "artifact://reg/old"}
    with pytest.raises(RuntimeError):
        service.start_regulatory(doc, old)

    failed_run = service.list_runs(graph="regulatory", status="FAILED")[0]
    recovered = service.retry(failed_run["workflow_id"])
    assert recovered["status"] == "COMPLETED"
    assert service.status(failed_run["workflow_id"])["status"] == "COMPLETED"

    with pytest.raises(ValueError, match="Only FAILED"):
        service.retry(failed_run["workflow_id"])


def test_transient_adapter_error_retries_before_succeeding():
    from orchestration.adapters import AgentUnavailable, run_with_retry

    attempts = {"count": 0}

    def flaky():
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise AgentUnavailable("temporary 503")
        return "ok"

    assert run_with_retry(flaky, max_attempts=2, backoff_seconds=0.0) == "ok"
    assert attempts["count"] == 2


def test_orchestration_api_runs_retry_and_async(service, monkeypatch):
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient
    import orchestration.api as orch_api

    test_app = FastAPI()
    test_app.state.orchestration_service = service

    @test_app.middleware("http")
    async def inject_scoped_tenant(request: Request, call_next):
        request.state.tenant_id = "tenant-a"
        return await call_next(request)

    test_app.include_router(orch_api.router)
    client = TestClient(test_app)

    resp = client.post("/v1/orchestration/assessments", json={
        "tenant_id": "tenant-a", "event": event(), "profile": profile("tenant-a"),
        "regulation": regulation(), "run_async": True,
    })
    assert resp.status_code == 200
    wf_id = resp.json()["workflow_id"]

    list_resp = client.get("/v1/orchestration/runs?graph=assessment")
    assert list_resp.status_code == 200
    assert any(r["workflow_id"] == wf_id for r in list_resp.json()["runs"])

    missing_retry = client.post("/v1/orchestration/runs/nonexistent/retry")
    assert missing_retry.status_code == 404
@pytest.mark.parametrize("adapter_name,stage", [("ImpactAdapter", "impact"), ("RemediationAdapter", "remediation")])
def test_failed_assessment_stage_stops_without_review(service, monkeypatch, adapter_name, stage):
    import orchestration.adapters as adapters

    def fail(*args, **kwargs):
        raise ValueError("invalid agent output")

    monkeypatch.setattr(getattr(adapters, adapter_name), "invoke", fail)
    result = service.start_assessment("tenant-a", event(), profile(), regulation())
    if stage == "remediation":
        result = service.resume(result["workflow_id"], {
            "decision": "APPROVED", "reviewer_id": "u1",
            "reviewer_role": "Compliance", "authenticated": True,
        }, "tenant-a")
    assert result["status"] == "FAILED"
    assert result["error"]["stage"] == stage
    assert "__interrupt__" not in result
    assert service.status(result["workflow_id"], "tenant-a")["status"] == "FAILED"


def test_graph_a_idempotently_dispatches_verified_event_to_graph_b(service):
    doc = {"document_id": "doc-2", "version_id": "v2", "title": "Directions", "content_hash": "new-2",
           "artifact_ref": "artifact://reg/v2", "semantic_changes": [{"new_text_span": "shall maintain evidence",
           "citation": "rbi:doc-2#7.2", "requires_human_review": False}]}
    old = {"document_id": "doc-2", "version_id": "v1", "content_hash": "old-2", "artifact_ref": "artifact://reg/v1"}
    target = {"profile": profile(), "regulation": regulation()}
    result = service.start_regulatory(doc, old, [target])
    event_id = result["verified_change_event"]["event_id"]
    assert result["dispatch"][0]["tenant_id"] == "tenant-a"
    assert service.dispatch_status(event_id)[0]["status"] == "DISPATCHED"
    assert service.dispatch(result["verified_change_event"], [profile()], {"tenant-a": regulation()}) == []
    assert len(service.dispatch_status(event_id)) == 1


def test_failed_dispatch_can_be_repaired_without_duplicate_outbox_row(service):
    first = service.dispatch(event(), [profile()], {})
    assert first[0]["error"]["type"] == "KeyError"
    assert service.dispatch_status(event()["event_id"])[0]["status"] == "RETRY"
    repaired = service.dispatch(event(), [profile()], {"tenant-a": regulation()})
    assert "result" in repaired[0]
    rows = service.dispatch_status(event()["event_id"])
    assert len(rows) == 1
    assert rows[0]["status"] == "DISPATCHED"


def test_regulatory_review_resume_preserves_and_dispatches_targets(service):
    doc = {"document_id": "doc-review", "version_id": "v2", "title": "Directions",
           "content_hash": "review-new", "artifact_ref": "artifact://reg/review-v2",
           "semantic_changes": [{"new_text_span": "shall maintain evidence",
                                  "citation": "rbi:doc-review#7.2", "requires_human_review": True}]}
    old = {"document_id": "doc-review", "version_id": "v1", "content_hash": "review-old",
           "artifact_ref": "artifact://reg/review-v1"}
    paused = service.start_regulatory(doc, old, [{"profile": profile(), "regulation": regulation()}])
    assert "__interrupt__" in paused
    completed = service.resume(paused["workflow_id"], {"decision": "APPROVED", "reviewer_id": "legal-1",
        "reviewer_role": "Legal", "authenticated": True})
    assert completed["status"] == "COMPLETED"
    assert completed["dispatch"][0]["tenant_id"] == "tenant-a"
    assert service.dispatch_status(completed["verified_change_event"]["event_id"])[0]["status"] == "DISPATCHED"
