"""Completion tests: real local agents, explicit synthetic records and provider doubles.

Actual PostgreSQL/PDF/worker/API integration remains in test_ingestion_langgraph.
"""
from copy import deepcopy
import json

import pytest

from orchestration.adapters import ApplicabilityAdapter, ImpactAdapter, RemediationAdapter
from orchestration.contracts import utcnow
from orchestration.projections import assessment_record
from orchestration.regulatory_metadata import validate_proposal
from regulatory.repositories import InMemoryProfileRepo
from tests.test_orchestration import event, profile, regulation
from tests.test_orchestration_api import make_client
from tests.test_tenant_assessment_integration import publication


def test_all_impacts_receive_remediation_and_unique_operational_artifacts():
    reg = regulation()
    reg["clauses"][0]["affected_business_areas"] = ["INTERNAL_CONTROLS", "REPORTING_PROCESSES"]
    second = deepcopy(reg["clauses"][0])
    second.update(clause_id="DL-8", clause_number="8", text="Synthetic second test requirement")
    reg["clauses"].append(second)
    facts = profile()
    applicable = ApplicabilityAdapter().invoke(facts, reg)
    impacted = ImpactAdapter().invoke(applicable, facts, reg)
    assert len(impacted["impacts"]) == 4
    published = {**event(), "changes": [{"clause_id": clause["clause_id"],
                 "citation": "synthetic:" + clause["clause_id"]} for clause in reg["clauses"]]}
    result = RemediationAdapter().invoke(impacted, facts, published, confidence=0.95, feedback="Synthetic revision")
    assert set(result["covered_impact_ids"]) == {i["impact_id"] for i in impacted["impacts"]}
    assert len(result["impact_plan_links"]) == 4
    assert len(result["tickets"]) >= 4
    for field, key in (("tickets", "ticket_id"), ("control_specifications", "control_id"), ("test_cases", "test_id")):
        assert len({item[key] for item in result[field]}) == len(result[field])
    assert all("Reviewer Revision: Synthetic revision" in t["acceptance_criteria"] for t in result["tickets"])
    assert result["closure_verified"] is False
    for link in result["impact_plan_links"]:
        own = [r for r in result["policy_redlines"] if r["target_clause_ref"] == link["clause_id"]]
        assert all(r["citations"] == ["synthetic:" + link["clause_id"]] for r in own)


def test_subscription_waits_for_metadata_then_recovers_real_applicability(tmp_path):
    client, service = make_client(tmp_path)
    profiles = InMemoryProfileRepo()
    client.app.state.profile_repo = profiles
    service.profile_repo = profiles
    try:
        assert client.put("/v1/orchestration/subscription", json={"enabled": True}).status_code == 422
        profiles.set_profile("tenant-a", profile(applicable=False))
        assert client.put("/v1/orchestration/subscription", json={"enabled": True}).status_code == 200
        reg = publication(service)
        run = service.status("synthetic-source", "")
        published = run["result"]["verified_change_event"]
        published["verified_at"] = utcnow()
        service.store.update_run("synthetic-source", "COMPLETED", run["result"])
        service.store.enqueue_subscribers(published, "synthetic-source")
        errors = service.drain_dispatches()
        assert "metadata missing" in errors[0]["error"]["message"]
        assert service.dispatch_status(published["event_id"])[0]["status"] == "RETRY"
        response = client.put("/v1/orchestration/regulatory/runs/synthetic-source/assessment-input", json={"regulation": reg})
        assert response.status_code == 200, response.text
        row = service.dispatch_status(published["event_id"])[0]
        assert row["status"] == "DISPATCHED"
        state = service.status(row["assessment_workflow_id"], "tenant-a")["result"]
        assert state["status"] == "CLOSED_NOT_APPLICABLE"
        assert state["integration"]["mode"] == "persisted_tenant_profile"
        assert service.drain_dispatches() == []
        changed = {**reg, "summary": "Different structured input"}
        assert client.put("/v1/orchestration/regulatory/runs/synthetic-source/assessment-input",
                          json={"regulation": changed}).status_code == 422
    finally:
        service.close()


def test_automatic_reference_survives_restart_and_uses_frozen_profile(tmp_path):
    client, first = make_client(tmp_path)
    profiles = InMemoryProfileRepo()
    profiles.set_profile("tenant-a", profile(applicable=False))
    first.profile_repo = profiles
    first.subscribe("tenant-a", True, profiles)
    reg = publication(first)
    run = first.status("synthetic-source", "")
    published = run["result"]["verified_change_event"]
    published["verified_at"] = utcnow()
    first.store.update_run("synthetic-source", "COMPLETED", run["result"])
    first.store.enqueue_subscribers(published, "synthetic-source")
    first.register_regulation("synthetic-source", reg, "synthetic-operator")
    first.close()
    from orchestration.service import OrchestrationService
    restored = OrchestrationService(tmp_path, profile_repo=profiles)
    try:
        restored.recover_pending()
        row = restored.dispatch_status(published["event_id"])[0]
        assert row["status"] == "DISPATCHED"
        profiles.set_profile("tenant-a", profile(applicable=True))
        restored.recover_pending()
        assert restored.status(row["assessment_workflow_id"], "tenant-a")["result"]["nbfc_profile"]["layer"] == "NBFC-BL"
        assert len(restored.list_runs(graph="assessment")) == 1
    finally:
        restored.close()


def test_opt_out_cancels_unresolved_work_and_enrolment_does_not_backfill(tmp_path):
    client, service = make_client(tmp_path)
    profiles = InMemoryProfileRepo()
    profiles.set_profile("tenant-a", profile())
    try:
        publication(service)
        published = service.status("synthetic-source", "")["result"]["verified_change_event"]
        published["verified_at"] = "2020-01-01T00:00:00+00:00"
        service.subscribe("tenant-a", True, profiles)
        service.store.enqueue_subscribers(published, "synthetic-source")
        assert service.dispatch_status(published["event_id"]) == []
        published["verified_at"] = utcnow()
        service.store.enqueue_subscribers(published, "synthetic-source")
        service.subscribe("tenant-a", False, profiles)
        service.drain_dispatches()
        assert service.dispatch_status(published["event_id"])[0]["status"] == "CANCELLED"
        assert service.list_runs(graph="assessment") == []
        # A later explicit tenant request may revive its own cancelled reference;
        # Beat itself never revives opted-out automatic requests.
        reg = regulation()
        reg["is_sample_data"] = True
        service.enqueue_persisted_assessment("tenant-a", "synthetic-source", reg, profiles)
        assert service.dispatch_status(published["event_id"])[0]["status"] == "PENDING"
        assert not service.store.dispatch_payload(published["event_id"], "tenant-a").get("resolve_registered")
    finally:
        service.close()


def test_metadata_proposals_require_real_quotes_and_do_not_register(tmp_path, monkeypatch):
    client, service = make_client(tmp_path)
    try:
        reg = publication(service)
        run = service.status("synthetic-source", "")
        published = run["result"]["verified_change_event"]
        doc = run["result"]["ingestion"]["document"]
        quote = reg["clauses"][0]["text"]
        fields = ["circular_number", "issue_date", "effective_date", "document_scope_criteria",
                  "clauses.DL-7.2.criteria", "clauses.DL-7.2.affected_business_areas", "clauses.DL-7.2.default_severity"]
        # Deliberate provider-output contract double; exact quotes do NOT prove
        # semantic entailment. The result must remain an unregistered proposal.
        candidate = {"regulation": reg, "evidence": {field: quote for field in fields}}
        result = validate_proposal(candidate, published, doc, quote)
        assert result["scope_verified"] is False
        assert service.store.registered_regulation("synthetic-source") is None
        candidate["evidence"]["issue_date"] = "Invented source quote"
        with pytest.raises(ValueError, match="exact"):
            validate_proposal(candidate, published, doc, quote)
        from app.config import settings
        monkeypatch.setattr(settings, "nvidia_api_key", "")
        response = client.post("/v1/orchestration/regulatory/runs/synthetic-source/assessment-input/propose")
        assert response.status_code == 502 and "no synthetic fallback" in response.json()["detail"]
        assert service.store.registered_regulation("synthetic-source") is None
    finally:
        service.close()


def test_assessment_projection_never_calls_degraded_output_compliant():
    state = {"workflow_id": "assess-synthetic", "idempotency_key": "synthetic", "nbfc_profile": profile(),
             "verified_change_event": event(), "regulation": regulation(), "verification": {
                 "verification_mode": "deterministic_only", "decision": "VERIFIED", "confidence": 1.0},
             "audit": []}
    result = assessment_record(state, "PLAN_APPROVED")
    assert result["status"] == "PENDING_REVIEW" and result["confidence"] == 0
    assert result["human_review_required"] is True
    assert result["evidence_status"] == "UNKNOWN"


def test_live_validation_preflight_does_not_claim_execution(monkeypatch, capsys):
    from scripts.validate_live_orchestration import main
    for key in ("COMPLYR_OPERATOR_API_KEY", "COMPLYR_TENANT_API_KEY", "COMPLYR_APPROVED_REGULATORY_WORKFLOW"):
        monkeypatch.delenv(key, raising=False)
    assert main(["--preflight"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED"


def test_pending_delivery_batches_are_bounded_and_prioritize_new_work(tmp_path):
    client, service = make_client(tmp_path)
    try:
        for index in range(55):
            service.store.enqueue_dispatch({"event_id": f"synthetic-batch-{index}"},
                                           {"profile": {"id": "tenant-a"}, "regulation": None})
        first = service.store.pending_dispatches()
        assert len(first) == 50
        for row in first:
            service.store.fail_dispatch(row["id"], "Synthetic missing dependency")
        second = service.store.pending_dispatches()
        assert [row["status"] for row in second[:5]] == ["PENDING"] * 5
        assert len(second) == 50
    finally:
        service.close()
