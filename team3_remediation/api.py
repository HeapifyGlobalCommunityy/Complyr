"""
Complyr Team 3: FastAPI Router & Service for Remediation Agent
Exposes production-ready REST API endpoints backed by PostgreSQL:
- GET    /v1/compliance/remediate: List tenant-scoped plans
- POST   /v1/compliance/remediate: Generate actionable plan (Tasks T23, T24, T25)
- POST   /v1/compliance/remediate/{plan_id}/approve: Human Review Gate sign-off (Tasks T26, T28)
- GET    /v1/compliance/remediate/{plan_id}/dossier: Interactive HTML/Word visual dossier
- POST   /v1/compliance/remediate/{plan_id}/dispatch: Dispatch APPROVED plan into actions
- GET    /v1/compliance/remediate/{plan_id}/actions: List plan actions
- PATCH  /v1/compliance/remediate/{plan_id}/actions/{action_id}: Update action status
- POST   /v1/compliance/remediate/{plan_id}/evidence: Submit resolution evidence
- GET    /v1/compliance/remediate/{plan_id}/evidence: List plan resolution evidence
- POST   /v1/compliance/remediate/{plan_id}/evidence/{evidence_id}/verify: Verify submitted evidence
- POST   /v1/compliance/remediate/{plan_id}/close: Verified remediation closure
- GET    /v1/compliance/remediate/{plan_id}: Retrieve plan
"""

import logging
from datetime import datetime
from typing import Any, Dict, Literal, Optional
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ValidationError

from app.auth_middleware import api_docs_enabled, authenticate_scoped_request

try:
    from .schemas import (
        ActionStatus,
        ImpactAssessmentInput,
        RemediationAction,
        RemediationClosureResult,
        RemediationPlan,
        RemediationResolutionEvidence,
        ResolutionEvidenceInput,
        ReviewStatus,
    )
    from .remediation_agent import RemediationAgent
    from .human_review import HumanReviewAgent, ReviewStateError
    from .store import (
        close_remediation_plan,
        create_actions_for_plan,
        get_actions,
        get_plan,
        get_resolution_evidence,
        list_plans,
        record_decision_in_db,
        save_plan,
        save_resolution_evidence,
        update_action_status,
        verify_resolution_evidence,
    )
except ImportError:
    from schemas import (
        ActionStatus,
        ImpactAssessmentInput,
        RemediationAction,
        RemediationClosureResult,
        RemediationPlan,
        RemediationResolutionEvidence,
        ResolutionEvidenceInput,
        ReviewStatus,
    )
    from remediation_agent import RemediationAgent
    from human_review import HumanReviewAgent, ReviewStateError
    from store import (
        close_remediation_plan,
        create_actions_for_plan,
        get_actions,
        get_plan,
        get_resolution_evidence,
        list_plans,
        record_decision_in_db,
        save_plan,
        save_resolution_evidence,
        update_action_status,
        verify_resolution_evidence,
    )

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Remediation"])

review_engine = HumanReviewAgent()
remediation_agent = RemediationAgent(human_review_agent=review_engine)


def _resolve_tenant_id(request: Optional[Request]) -> str:
    """Resolve authenticated tenant exclusively from request.state.tenant_id (fail closed)."""
    if request is None:
        raise HTTPException(status_code=401, detail="Authenticated request context required.")
    tenant_id = getattr(request.state, "tenant_id", None)
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required.")
    return tenant_id.strip()


def _translate_store_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(status_code=422, detail="Invalid request payload.")
    if isinstance(exc, ReviewStateError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=409, detail=str(exc))
    logger.exception("Unhandled remediation persistence error")
    return HTTPException(status_code=500, detail="Internal server error.")


class ApprovalRequest(BaseModel):
    reviewer_name: str
    reviewer_role: str  # e.g. "GENERAL_COUNSEL", "CHIEF_RISK_OFFICER", "CISO"
    decision: Literal[
        ReviewStatus.APPROVED,
        ReviewStatus.REJECTED,
        ReviewStatus.CHANGES_REQUESTED,
    ]
    comments: str


class ActionStatusUpdateRequest(BaseModel):
    status: ActionStatus
    external_ref: Optional[str] = None


class VerifyEvidenceRequest(BaseModel):
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
    require_signoff: bool = True
    signoff: Optional[Dict[str, Any] | str] = None
    verifier_id: Optional[str] = None
    verifier_role: Optional[str] = None


class ClosePlanRequest(BaseModel):
    closed_by: Optional[str] = None
    actor_role: Optional[str] = None
    notes: Optional[str] = None


@router.get("/v1/compliance/remediate/health", tags=["System"])
def remediation_health():
    return {
        "status": "healthy",
        "service": "Complyr Remediation Agent",
        "team": "Team 3",
        "tasks_supported": ["T23", "T24", "T25", "T26", "T28"],
    }


@router.get("/v1/compliance/remediate", response_model=list[RemediationPlan])
def list_remediation_plans(
    request: Request,
    review_status: Optional[ReviewStatus] = None,
    limit: int = 50,
):
    """Lists remediation plans belonging only to the authenticated tenant."""
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 200.")
    tenant_id = _resolve_tenant_id(request)
    try:
        return list_plans(tenant_id=tenant_id, review_status=review_status, limit=limit)
    except Exception as exc:
        raise _translate_store_error(exc)


@router.post("/v1/compliance/remediate", response_model=RemediationPlan)
def generate_remediation_plan(gap_input: ImpactAssessmentInput, request: Request):
    """Takes a verified compliance gap and generates policy redlines (T23),
    Jira tickets and test cases (T24), vendor questionnaires (T25), and routes for approval (T26).
    """
    tenant_id = _resolve_tenant_id(request)
    plan = remediation_agent.generate_remediation_plan(gap_input)
    try:
        save_plan(plan, tenant_id=tenant_id)
    except Exception as exc:
        raise _translate_store_error(exc)
    return plan


@router.get("/v1/compliance/remediate/{plan_id}", response_model=RemediationPlan)
def get_remediation_plan(plan_id: str, request: Request):
    """Retrieves an existing tenant-scoped remediation plan by its ID from PostgreSQL."""
    tenant_id = _resolve_tenant_id(request)
    try:
        plan = get_plan(plan_id, tenant_id=tenant_id)
    except Exception as exc:
        raise _translate_store_error(exc)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")
    return plan


@router.post("/v1/compliance/remediate/{plan_id}/approve", tags=["Governance & Human Review"])
def record_human_approval(plan_id: str, approval: ApprovalRequest, request: Request):
    """Records human review decision (CRO, CISO, GC sign-off) and updates evidence hash in PostgreSQL."""
    tenant_id = _resolve_tenant_id(request)
    try:
        plan = get_plan(plan_id, tenant_id=tenant_id)
    except Exception as exc:
        raise _translate_store_error(exc)
    if plan is None:
        raise HTTPException(
            status_code=404,
            detail=f"Plan '{plan_id}' not found. Please generate a new plan first via POST /v1/compliance/remediate.",
        )

    try:
        updated_plan = review_engine.record_decision(
            plan=plan,
            reviewer_name=approval.reviewer_name,
            reviewer_role=approval.reviewer_role,
            decision=approval.decision,
            comments=approval.comments,
        )
        latest_decision = updated_plan.review_decisions[-1]

        if approval.decision == ReviewStatus.CHANGES_REQUESTED:
            updated_plan = review_engine.apply_revision(
                updated_plan,
                reviewer_role=approval.reviewer_role,
                comments=approval.comments,
            )
            record_decision_in_db(updated_plan, latest_decision, tenant_id=tenant_id)
            return {
                "remediation_id": plan_id,
                "decision": ReviewStatus.CHANGES_REQUESTED.value,
                "review_status": updated_plan.review_status.value,
                "iteration": updated_plan.revision,
                "revision": updated_plan.revision,
                "evidence_hash": updated_plan.audit_hash,
                "feedback_incorporated": approval.comments,
                "message": (
                    f"Changes requested by {approval.reviewer_role}. "
                    f"Plan automatically re-drafted into Iteration #{updated_plan.revision}."
                ),
            }

        record_decision_in_db(updated_plan, latest_decision, tenant_id=tenant_id)

        return {
            "remediation_id": plan_id,
            "review_status": updated_plan.review_status.value,
            "revision": updated_plan.revision,
            "evidence_hash": updated_plan.audit_hash,
            "decisions_count": len(updated_plan.review_decisions),
            "message": f"Decision recorded successfully by {approval.reviewer_name} ({approval.reviewer_role}).",
        }
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except ReviewStateError as se:
        raise HTTPException(status_code=409, detail=str(se))
    except ValueError as ve:
        raise HTTPException(status_code=422, detail=str(ve))
    except Exception as exc:
        raise _translate_store_error(exc)


@router.get("/v1/compliance/remediate/{plan_id}/dossier", response_class=HTMLResponse, tags=["Assurance"])
def get_visual_dossier(plan_id: str, request: Request):
    """Serves the interactive visual HTML/Word dossier with color-coded redlines and Task T29 audit trail."""
    tenant_id = _resolve_tenant_id(request)
    try:
        plan = get_plan(plan_id, tenant_id=tenant_id)
    except Exception as exc:
        raise _translate_store_error(exc)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")

    return HTMLResponse(content=remediation_agent.render_html_word_dossier(plan))


@router.post(
    "/v1/compliance/remediate/{plan_id}/dispatch",
    response_model=list[RemediationAction],
    tags=["Execution"],
)
def dispatch_remediation_plan(plan_id: str, request: Request):
    """Dispatches an APPROVED plan into trackable actions without duplicating repeated dispatches."""
    tenant_id = _resolve_tenant_id(request)
    try:
        return create_actions_for_plan(plan_id, tenant_id=tenant_id)
    except Exception as exc:
        raise _translate_store_error(exc)


@router.get(
    "/v1/compliance/remediate/{plan_id}/actions",
    response_model=list[RemediationAction],
    tags=["Execution"],
)
def list_plan_actions(plan_id: str, request: Request):
    """Returns remediation actions belonging to the requested plan and authenticated tenant."""
    tenant_id = _resolve_tenant_id(request)
    try:
        return get_actions(plan_id, tenant_id=tenant_id)
    except Exception as exc:
        raise _translate_store_error(exc)


@router.patch(
    "/v1/compliance/remediate/{plan_id}/actions/{action_id}",
    response_model=RemediationAction,
    tags=["Execution"],
)
def update_plan_action_status(
    plan_id: str,
    action_id: str,
    update: ActionStatusUpdateRequest,
    request: Request,
):
    """Updates an action's execution status after validating tenant, plan, and transition rules."""
    tenant_id = _resolve_tenant_id(request)
    try:
        return update_action_status(
            action_id,
            update.status,
            tenant_id=tenant_id,
            plan_id=plan_id,
            external_ref=update.external_ref,
        )
    except Exception as exc:
        raise _translate_store_error(exc)


@router.post(
    "/v1/compliance/remediate/{plan_id}/evidence",
    response_model=RemediationResolutionEvidence,
    tags=["Assurance"],
)
def submit_resolution_evidence(
    plan_id: str,
    evidence: ResolutionEvidenceInput,
    request: Request,
    vault_entry_id: Optional[str] = None,
):
    """Persists resolution evidence scoped to the authenticated request tenant."""
    tenant_id = _resolve_tenant_id(request)
    try:
        return save_resolution_evidence(
            plan_id,
            evidence,
            tenant_id=tenant_id,
            vault_entry_id=vault_entry_id,
        )
    except Exception as exc:
        raise _translate_store_error(exc)


@router.get(
    "/v1/compliance/remediate/{plan_id}/evidence",
    response_model=list[RemediationResolutionEvidence],
    tags=["Assurance"],
)
def list_plan_evidence(
    plan_id: str,
    request: Request,
    action_id: Optional[str] = None,
):
    """Returns resolution evidence scoped strictly to the authenticated tenant and requested plan."""
    tenant_id = _resolve_tenant_id(request)
    try:
        return get_resolution_evidence(plan_id, tenant_id=tenant_id, action_id=action_id)
    except Exception as exc:
        raise _translate_store_error(exc)


@router.post(
    "/v1/compliance/remediate/{plan_id}/evidence/{evidence_id}/verify",
    response_model=RemediationResolutionEvidence,
    tags=["Assurance"],
)
def verify_plan_evidence(
    plan_id: str,
    evidence_id: str,
    request: Request,
    body: Optional[VerifyEvidenceRequest] = None,
):
    """Deterministically verifies submitted evidence, updates action status if qualified, and logs to Audit Vault."""
    tenant_id = _resolve_tenant_id(request)
    cfg = body or VerifyEvidenceRequest()
    try:
        return verify_resolution_evidence(
            plan_id,
            evidence_id,
            tenant_id=tenant_id,
            period_start=cfg.period_start,
            period_end=cfg.period_end,
            require_signoff=cfg.require_signoff,
            signoff=cfg.signoff,
            verifier_id=cfg.verifier_id,
            verifier_role=cfg.verifier_role,
        )
    except Exception as exc:
        raise _translate_store_error(exc)


@router.post(
    "/v1/compliance/remediate/{plan_id}/close",
    response_model=RemediationClosureResult,
    tags=["Assurance"],
)
def close_plan(
    plan_id: str,
    request: Request,
    body: Optional[ClosePlanRequest] = None,
):
    """Closes a remediation plan only after all actions are VERIFIED/WAIVED and creates the final Evidence Pack."""
    tenant_id = _resolve_tenant_id(request)
    cfg = body or ClosePlanRequest()
    try:
        return close_remediation_plan(
            plan_id,
            tenant_id=tenant_id,
            closed_by=cfg.closed_by,
            actor_role=cfg.actor_role,
            notes=cfg.notes,
        )
    except Exception as exc:
        raise _translate_store_error(exc)


# Standalone FastAPI app (for `uvicorn team3_remediation.api:app`)
app = FastAPI(
    title="Complyr Remediation Agent API (Team 3)",
    description="Regulatory change to control action plane for Indian NBFCs (Tasks T23, T24, T25, T26)",
    version="1.0.0",
    docs_url="/docs" if api_docs_enabled() else None,
    redoc_url="/redoc" if api_docs_enabled() else None,
    openapi_url="/openapi.json" if api_docs_enabled() else None,
)


@app.middleware("http")
async def standalone_api_key_authentication(request: Request, call_next):
    """Keep the standalone service on the same tenant and scope boundary."""
    return await authenticate_scoped_request(request, call_next)


app.include_router(router)
