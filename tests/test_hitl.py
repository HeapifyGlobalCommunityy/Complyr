from fastapi import HTTPException
import pytest

from orchestration import api as orchestration_api
from orchestration.service import OrchestrationService
from tests.test_orchestration import event, profile, regulation


@pytest.fixture
def hitl_service(tmp_path, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    svc = OrchestrationService(tmp_path)
    yield svc
    svc.close()


def _pause_at_remediation_review(svc: OrchestrationService, tenant_id: str = "tenant-a") -> str:
    paused = svc.start_assessment(tenant_id, event(), profile(tenant_id), regulation())
    assert "__interrupt__" in paused
    workflow_id = paused["workflow_id"]
    step2 = svc.resume(
        workflow_id,
        {
            "decision": "APPROVED",
            "reviewer_id": "u1",
            "reviewer_role": "Compliance",
            "authenticated": True,
        },
        tenant_id,
    )
    assert "__interrupt__" in step2
    return workflow_id


def test_pending_reviews_queue_and_tenant_isolation(hitl_service):
    workflow_id = _pause_at_remediation_review(hitl_service, "tenant-a")

    pending_a = hitl_service.pending_reviews("tenant-a")
    assert len(pending_a) == 1
    assert pending_a[0]["workflow_id"] == workflow_id
    assert pending_a[0]["interrupt_kind"] == "REMEDIATION_PLAN_APPROVAL"
    assert "CHIEF_RISK_OFFICER" in pending_a[0]["assigned_reviewers"]

    # Other tenants must not see tenant-a's pending reviews
    assert hitl_service.pending_reviews("tenant-b") == []

    # After approval, workflow leaves the pending queue
    hitl_service.resume(
        workflow_id,
        {
            "decision": "APPROVED",
            "reviewer_id": "u2",
            "reviewer_role": "CRO",
            "authenticated": True,
        },
        "tenant-a",
    )
    assert hitl_service.pending_reviews("tenant-a") == []


def test_changes_requested_loops_back_redrafts_and_pauses_again(hitl_service):
    workflow_id = _pause_at_remediation_review(hitl_service, "tenant-a")

    # Empty comments on CHANGES_REQUESTED should fail
    with pytest.raises(ValueError, match="comments are required"):
        hitl_service.resume(
            workflow_id,
            {
                "decision": "CHANGES_REQUESTED",
                "reviewer_id": "u2",
                "reviewer_role": "CRO",
                "authenticated": True,
                "comments": "   ",
            },
            "tenant-a",
        )

    # Valid CHANGES_REQUESTED loops back to remediation, redrafts, and pauses again
    redrafted = hitl_service.resume(
        workflow_id,
        {
            "decision": "CHANGES_REQUESTED",
            "reviewer_id": "u2",
            "reviewer_role": "CRO",
            "authenticated": True,
            "comments": "Add explicit SLA timeline to vendor ticket",
        },
        "tenant-a",
    )
    assert "__interrupt__" in redrafted
    tickets = redrafted["remediation"]["tickets"]
    assert any(
        "Reviewer Revision: Add explicit SLA timeline to vendor ticket" in ac
        for t in tickets
        for ac in t["acceptance_criteria"]
    )

    # Now approve the updated plan -> completes and creates audit pack
    approved = hitl_service.resume(
        workflow_id,
        {
            "decision": "APPROVED",
            "reviewer_id": "u2",
            "reviewer_role": "CRO",
            "authenticated": True,
            "comments": "Looks good now",
        },
        "tenant-a",
    )
    assert approved["status"] == "PLAN_APPROVED"
    assert approved["closure"]["plan_authorized"] is True


def test_unauthorized_role_and_double_resume_blocked(hitl_service):
    workflow_id = _pause_at_remediation_review(hitl_service, "tenant-a")

    with pytest.raises(PermissionError, match="not authorized"):
        hitl_service.resume(
            workflow_id,
            {
                "decision": "APPROVED",
                "reviewer_id": "u99",
                "reviewer_role": "INTERN",
                "authenticated": True,
            },
            "tenant-a",
        )

    # Approve properly
    hitl_service.resume(
        workflow_id,
        {
            "decision": "APPROVED",
            "reviewer_id": "u2",
            "reviewer_role": "CRO",
            "authenticated": True,
        },
        "tenant-a",
    )

    # Resuming an already completed workflow should fail
    with pytest.raises(ValueError, match="not paused"):
        hitl_service.resume(
            workflow_id,
            {
                "decision": "APPROVED",
                "reviewer_id": "u2",
                "reviewer_role": "CRO",
                "authenticated": True,
            },
            "tenant-a",
        )


def test_hitl_api_pending_and_resume_endpoints(hitl_service, monkeypatch):
    from types import SimpleNamespace


    workflow_id = _pause_at_remediation_review(hitl_service, "tenant-a")

    # Auth dependency check (missing tenant_id on request.state -> 401)
    with pytest.raises(HTTPException) as auth_exc:
        orchestration_api.actor(SimpleNamespace(state=SimpleNamespace()))
    assert auth_exc.value.status_code == 401

    tenant = orchestration_api.actor(SimpleNamespace(state=SimpleNamespace(tenant_id="tenant-a")))
    pending = orchestration_api.pending_reviews(tenant=tenant, service=hitl_service)
    assert len(pending["reviews"]) == 1
    assert pending["reviews"][0]["workflow_id"] == workflow_id

    # Unauthorized role -> 403
    with pytest.raises(HTTPException) as bad_role:
        orchestration_api.resume(
            workflow_id,
            orchestration_api.ResumeRequest(
                decision="APPROVED", reviewer_id="u9", reviewer_role="GUEST", comments="ok"
            ),
            tenant=tenant,
            service=hitl_service,
        )
    assert bad_role.value.status_code == 403

    # Approve via API handler -> succeeds
    ok = orchestration_api.resume(
        workflow_id,
        orchestration_api.ResumeRequest(
            decision="APPROVED", reviewer_id="u2", reviewer_role="CRO", comments="Approved"
        ),
        tenant=tenant,
        service=hitl_service,
    )
    assert ok["status"] == "PLAN_APPROVED"

    # Double resume -> 409 Conflict
    with pytest.raises(HTTPException) as conflict:
        orchestration_api.resume(
            workflow_id,
            orchestration_api.ResumeRequest(
                decision="APPROVED", reviewer_id="u2", reviewer_role="CRO", comments="Again"
            ),
            tenant=tenant,
            service=hitl_service,
        )
    assert conflict.value.status_code == 409
