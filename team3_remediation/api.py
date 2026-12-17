"""
Complyr Team 3: FastAPI Router & Service for Remediation Agent
Exposes production-ready REST API endpoints backed by PostgreSQL:
- POST /v1/compliance/remediate: Generate actionable plan (Tasks T23, T24, T25)
- POST /v1/compliance/remediate/{plan_id}/approve: Human Review Gate sign-off (Tasks T26, T28)
- GET  /v1/compliance/remediate/{plan_id}/dossier: Interactive HTML/Word visual dossier
- GET  /v1/compliance/remediate/{plan_id}: Retrieve plan
"""

import os
import tempfile
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.auth_middleware import api_docs_enabled, authenticate_scoped_request

try:
    from .schemas import ImpactAssessmentInput, RemediationPlan, ReviewStatus
    from .remediation_agent import RemediationAgent
    from .human_review import HumanReviewAgent, ReviewStateError
    from .store import get_plan, record_decision_in_db, save_plan
except ImportError:
    from schemas import ImpactAssessmentInput, RemediationPlan, ReviewStatus
    from remediation_agent import RemediationAgent
    from human_review import HumanReviewAgent, ReviewStateError
    from store import get_plan, record_decision_in_db, save_plan

router = APIRouter(tags=["Remediation"])

review_engine = HumanReviewAgent()
remediation_agent = RemediationAgent(human_review_agent=review_engine)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOSSIER_PATH = os.path.join(PROJECT_ROOT, "remediation_dossier.html")


class ApprovalRequest(BaseModel):
    reviewer_name: str
    reviewer_role: str  # e.g. "GENERAL_COUNSEL", "CHIEF_RISK_OFFICER", "CISO"
    decision: ReviewStatus
    comments: str


@router.get("/v1/compliance/remediate/health", tags=["System"])
def remediation_health():
    return {
        "status": "healthy",
        "service": "Complyr Remediation Agent",
        "team": "Team 3",
        "tasks_supported": ["T23", "T24", "T25", "T26", "T28"],
    }


@router.post("/v1/compliance/remediate", response_model=RemediationPlan)
def generate_remediation_plan(gap_input: ImpactAssessmentInput, request: Request):
    """Takes a verified compliance gap and generates policy redlines (T23),
    Jira tickets and test cases (T24), vendor questionnaires (T25), and routes for approval (T26).
    """
    tenant_id = getattr(request.state, "tenant_id", "default")
    plan = remediation_agent.generate_remediation_plan(gap_input)
    save_plan(plan, tenant_id=tenant_id)
    remediation_agent.export_html_word_dossier(plan, DOSSIER_PATH)
    return plan


@router.get("/v1/compliance/remediate/{plan_id}", response_model=RemediationPlan)
def get_remediation_plan(plan_id: str, request: Request):
    """Retrieves an existing remediation plan by its ID from PostgreSQL (caller's tenant only)."""
    plan = get_plan(plan_id, tenant_id=getattr(request.state, "tenant_id", "default"))
    if plan is None:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")
    return plan


@router.post("/v1/compliance/remediate/{plan_id}/approve", tags=["Governance & Human Review"])
def record_human_approval(plan_id: str, approval: ApprovalRequest, request: Request):
    """Records human review decision (CRO, CISO, GC sign-off) and updates evidence hash in PostgreSQL."""
    tenant_id = getattr(request.state, "tenant_id", "default")
    plan = get_plan(plan_id, tenant_id=tenant_id)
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
            for t in updated_plan.tickets:
                t.acceptance_criteria.append(
                    f"Reviewer Revision ({approval.reviewer_role}): {approval.comments}"
                )
            updated_plan.audit_hash = review_engine.compute_plan_hash(updated_plan)
            record_decision_in_db(updated_plan, latest_decision, tenant_id=tenant_id)
            remediation_agent.export_html_word_dossier(updated_plan, DOSSIER_PATH)
            return {
                "remediation_id": plan_id,
                "review_status": "CHANGES_REQUESTED",
                "iteration": 2,
                "evidence_hash": updated_plan.audit_hash,
                "feedback_incorporated": approval.comments,
                "message": f"Changes requested by {approval.reviewer_role}. Plan automatically re-drafted into Iteration #2.",
            }

        record_decision_in_db(updated_plan, latest_decision, tenant_id=tenant_id)
        remediation_agent.export_html_word_dossier(updated_plan, DOSSIER_PATH)

        return {
            "remediation_id": plan_id,
            "review_status": updated_plan.review_status.value,
            "evidence_hash": updated_plan.audit_hash,
            "decisions_count": len(updated_plan.review_decisions),
            "message": f"Decision recorded successfully by {approval.reviewer_name} ({approval.reviewer_role}).",
        }
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except ValueError as ve:
        raise HTTPException(status_code=422, detail=str(ve))
    except ReviewStateError as se:
        raise HTTPException(status_code=409, detail=str(se))


@router.get("/v1/compliance/remediate/{plan_id}/dossier", response_class=HTMLResponse, tags=["Assurance"])
def get_visual_dossier(plan_id: str, request: Request):
    """Serves the interactive visual HTML/Word dossier with color-coded redlines and Task T29 audit trail."""
    plan = get_plan(plan_id, tenant_id=getattr(request.state, "tenant_id", "default"))
    if plan is None:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")

    # Keep generated customer dossiers isolated per request. A shared output
    # path can let concurrent requests overwrite one another across tenants.
    with tempfile.TemporaryDirectory(prefix="complyr-dossier-") as temp_dir:
        dossier_path = os.path.join(temp_dir, "remediation_dossier.html")
        remediation_agent.export_html_word_dossier(plan, dossier_path)
        with open(dossier_path, "r", encoding="utf-8") as f:
            return f.read()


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
