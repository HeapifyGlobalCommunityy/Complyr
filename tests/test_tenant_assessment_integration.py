"""Contract/security tests with explicitly seeded synthetic publication records.

Real PDF + PostgreSQL + agent execution is tested in test_ingestion_langgraph.py.
These records test rejection paths; they do not claim live corpus verification.
"""
from copy import deepcopy

import pytest

from orchestration.tenant_integration import validate_profile, validate_regulation, validated_source
from regulatory.repositories import InMemoryProfileRepo
from tests.test_orchestration import profile, regulation
from tests.test_orchestration_api import make_client


def publication(service):
    structured = regulation()
    structured["is_sample_data"] = True
    document = {"document_id": structured["id"], "version_id": 2,
                "title": structured["title"], "source_url": structured["source_url"],
                "content_hash": "synthetic-unit-test", "artifact_ref": "object://synthetic",
                "publication_date": structured["issue_date"]}
    change = {"clause_id": "DL-7.2", "new_text_span": structured["clauses"][0]["text"],
              "document_id": "2", "citation": "corpus:2#DL-7.2"}
    verification = {"decision": "VERIFIED", "verification_mode": "deterministic_only",
                    "human_decision": {"authenticated": True, "decision": "APPROVED"}}
    event = {**document, "event_id": "synthetic-publication", "workflow_id": "synthetic-source",
             "changes": [change], "verification": verification, "citations": [change["citation"]]}
    state = {"ingestion": {"integration_mode": "real_persisted", "document": document},
             "diff": {"integration_mode": "real_persisted"}, "verified_change_event": event}
    service.store.create_run("synthetic-source", "regulatory", "", "synthetic-source")
    service.store.update_run("synthetic-source", "COMPLETED", state)
    return structured


def test_profile_api_preserves_unknowns_and_tenant_boundary(tmp_path):
    client, service = make_client(tmp_path)
    client.app.state.profile_repo = InMemoryProfileRepo()
    try:
        assert client.get("/v1/orchestration/profile").status_code == 404
        assert client.put("/v1/orchestration/profile", json=profile("tenant-b")).status_code == 403
        assert client.put("/v1/orchestration/profile", json={"id": "tenant-a"}).status_code == 422
        assert client.put("/v1/orchestration/profile", json={"id": "tenant-a", "name": " "}).status_code == 422
        saved = client.put("/v1/orchestration/profile", json={"id": "tenant-a", "name": "Synthetic test company"})
        assert saved.status_code == 200
        assert saved.json()["layer"] is None
        assert client.get("/v1/orchestration/profile").json() == saved.json()
        assert client.app.state.profile_repo.get_profile("tenant-b") is None
    finally:
        service.close()


@pytest.mark.parametrize("mutation", [
    lambda run: run.update(status="PAUSED"),
    lambda run: run.update(graph="assessment"),
    lambda run: run.update(tenant_id="tenant-b"),
    lambda run: run["result"]["ingestion"].update(integration_mode="contract_input"),
    lambda run: run["result"]["diff"].update(integration_mode="contract_input"),
    lambda run: run["result"]["verified_change_event"].update(workflow_id="other"),
    lambda run: run["result"]["verified_change_event"].update(content_hash="altered"),
    lambda run: run["result"]["verified_change_event"]["verification"].pop("human_decision"),
    lambda run: run["result"]["verified_change_event"]["verification"].update(verification_mode="contract_input"),
    lambda run: run["result"]["verified_change_event"]["changes"][0].update(document_id="other"),
    lambda run: run["result"]["verified_change_event"]["changes"][0].update(new_text_span=""),
])
def test_source_validation_rejects_unpublished_contract_or_unapproved_events(tmp_path, mutation):
    client, service = make_client(tmp_path)
    try:
        publication(service)
        run = service.status("synthetic-source", "")
        mutation(run)
        with pytest.raises((ValueError, KeyError)):
            validated_source(run)
        assert service.list_runs(graph="assessment") == []
    finally:
        service.close()


@pytest.mark.parametrize("mutation", [
    lambda reg: reg.update(issue_date="unknown"),
    lambda reg: reg.update(effective_date=""),
    lambda reg: reg.update(issue_date="2025-01-01"),
    lambda reg: reg.update(circular_number=" "),
    lambda reg: reg.update(id="different"),
    lambda reg: reg.update(source_url="https://example.com/wrong"),
    lambda reg: reg.update(title="Invented title"),
    lambda reg: reg.update(clauses=[]),
    lambda reg: reg.pop("document_scope_criteria"),
    lambda reg: reg["clauses"][0].pop("criteria"),
    lambda reg: reg["clauses"][0].update(affected_business_areas=[]),
    lambda reg: reg["clauses"][0].update(affected_business_areas=["NOT_A_REAL_AREA"]),
    lambda reg: reg["clauses"][0].update(default_severity="UNKNOWN"),
    lambda reg: reg["clauses"][0].pop("default_severity"),
    lambda reg: reg.update(unknown_scope="test"),
    lambda reg: reg["clauses"][0].update(unknown_scope="test"),
    lambda reg: reg["clauses"][0]["criteria"].update(requires_lsp_usag=True),
    lambda reg: reg["document_scope_criteria"].update(target_layers=["middle_layer"]),
    lambda reg: reg["document_scope_criteria"].update(deposit_status="incorrect"),
    lambda reg: reg["document_scope_criteria"].update(min_asset_size_cr=-1),
    lambda reg: reg["document_scope_criteria"].update(min_asset_size_cr=1000, max_asset_size_cr=500),
    lambda reg: reg["clauses"][0].update(text="Invented obligation"),
    lambda reg: reg["clauses"].append(deepcopy(reg["clauses"][0])),
])
def test_regulation_requires_explicit_metadata_and_exact_published_clauses(tmp_path, mutation):
    client, service = make_client(tmp_path)
    try:
        reg = publication(service)
        event, doc = validated_source(service.status("synthetic-source", ""))
        mutation(reg)
        with pytest.raises(ValueError):
            validate_regulation(reg, event, doc)
    finally:
        service.close()


def test_missing_saved_profile_and_repository_are_visible(tmp_path):
    client, service = make_client(tmp_path)
    try:
        reg = publication(service)
        body = {"regulatory_workflow_id": "synthetic-source", "regulation": reg}
        path = "/v1/orchestration/assessments/from-regulatory"
        assert client.post(path, json=body).status_code == 503
        client.app.state.profile_repo = InMemoryProfileRepo()
        response = client.post(path, json=body)
        assert response.status_code == 422
        assert service.dispatch_status("synthetic-publication") == []
        assert client.post(path, json={**body, "profile": profile()}).status_code == 422
        assert client.post(path, json={**body, "regulatory_workflow_id": "missing"}).status_code == 404
    finally:
        service.close()


def test_frozen_dispatch_payload_cannot_be_overwritten_on_retry(tmp_path):
    client, service = make_client(tmp_path)
    profiles = InMemoryProfileRepo()
    profiles.set_profile("tenant-a", profile())
    try:
        reg = publication(service)
        event_id = service.enqueue_persisted_assessment("tenant-a", "synthetic-source", reg, profiles)
        first = service.store.dispatch_payload(event_id, "tenant-a")
        service.store.fail_dispatch(service.dispatch_status(event_id)[0]["id"], "Synthetic transient failure")
        assert service.enqueue_persisted_assessment("tenant-a", "synthetic-source", reg, profiles) == event_id
        # Legacy re-enqueue must not replace this path's accepted snapshot.
        service.store.enqueue_dispatch(first["event"], {"profile": profile(), "regulation": {"invented": True}})
        assert service.store.dispatch_payload(event_id, "tenant-a") == first
        profiles.set_profile("tenant-a", {**profile(), "asset_size_cr": 6000})
        with pytest.raises(ValueError, match="different input snapshots"):
            service.enqueue_persisted_assessment("tenant-a", "synthetic-source", reg, profiles)
        assert len(service.dispatch_status(event_id)) == 1
        assert service.store.dispatch_payload(event_id, "tenant-b") is None
    finally:
        service.close()


def test_tampered_snapshot_is_not_executed(tmp_path):
    client, service = make_client(tmp_path)
    profiles = InMemoryProfileRepo()
    profiles.set_profile("tenant-a", profile())
    try:
        import json
        reg = publication(service)
        event_id = service.enqueue_persisted_assessment("tenant-a", "synthetic-source", reg, profiles)
        payload = service.store.dispatch_payload(event_id, "tenant-a")
        payload["profile"]["name"] = "Tampered"
        service.store.conn.execute("UPDATE dispatch_outbox SET payload_json=? WHERE event_id=?",
                                   (json.dumps(payload), event_id))
        service.store.conn.commit()
        errors = service.drain_dispatches(event_id, "tenant-a")
        assert "integrity" in errors[0]["error"]["message"]
        assert service.dispatch_status(event_id)[0]["status"] == "RETRY"
        assert service.list_runs(graph="assessment") == []
    finally:
        service.close()


def test_persisted_api_runs_real_not_applicable_agent_and_keeps_provenance(tmp_path):
    client, service = make_client(tmp_path)
    client.app.state.profile_repo = InMemoryProfileRepo()
    try:
        reg = publication(service)
        assert client.put("/v1/orchestration/profile", json=profile(applicable=False)).status_code == 200
        path = "/v1/orchestration/assessments/from-regulatory"
        body = {"regulatory_workflow_id": "synthetic-source", "regulation": reg}
        assert client.post(path, json=body).status_code == 202
        assert client.post(path, json=body).status_code == 202
        rows = client.get("/v1/orchestration/events/synthetic-publication/dispatch").json()
        assert len(rows) == 1 and rows[0]["status"] == "DISPATCHED"
        result = client.get("/v1/orchestration/runs/" + rows[0]["assessment_workflow_id"]).json()
        assert result["status"] == "CLOSED_NOT_APPLICABLE"
        assert result["result"]["applicability"]["agent_version"] == "ApplicabilityAgent"
        assert result["result"]["integration"]["mode"] == "persisted_tenant_profile"
        assert service.history(result["workflow_id"], "tenant-a")[0]["event_type"] == "assessment.inputs_bound"
        assert len(service.list_runs(graph="assessment")) == 1
    finally:
        service.close()
