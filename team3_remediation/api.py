"""
Complyr Team 3: FastAPI REST Service for Remediation Agent
Exposes production-ready REST API endpoints for:
- POST /v1/compliance/remediate: Generate actionable plan (Tasks T23, T24, T25)
- POST /v1/compliance/remediate/{plan_id}/approve: Human Review Gate sign-off (Tasks T26, T28)
- GET  /v1/compliance/remediate/{plan_id}/dossier: Interactive HTML/Word visual dossier
- GET  /v1/compliance/remediate/health: Health check endpoint
"""

import os
from fastapi import FastAPI, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from typing import Dict, Optional

try:
    from .schemas import ImpactAssessmentInput, RemediationPlan, ReviewStatus, RiskSeverity
    from .remediation_agent import RemediationAgent
    from .human_review import HumanReviewAgent
except ImportError:
    from schemas import ImpactAssessmentInput, RemediationPlan, ReviewStatus, RiskSeverity
    from remediation_agent import RemediationAgent
    from human_review import HumanReviewAgent

app = FastAPI(
    title="Complyr Remediation Agent API (Team 3)",
    description="Regulatory change to control action plane for Indian NBFCs (Tasks T23, T24, T25, T26)",
    version="1.0.0"
)

# In-memory store for generated plans
PLANS_DB: Dict[str, RemediationPlan] = {}

review_engine = HumanReviewAgent()
remediation_agent = RemediationAgent(human_review_agent=review_engine)

# Guaranteed absolute path to remediation_dossier.html in the complyr root directory
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOSSIER_PATH = os.path.join(PROJECT_ROOT, "remediation_dossier.html")


class ApprovalRequest(BaseModel):
    reviewer_name: str
    reviewer_role: str  # e.g. "GENERAL_COUNSEL", "CHIEF_RISK_OFFICER", "CISO"
    decision: ReviewStatus
    comments: str


@app.get("/health", tags=["System"])
def health_check():
    return {
        "status": "healthy",
        "service": "Complyr Remediation Agent",
        "team": "Team 3",
        "tasks_supported": ["T23", "T24", "T25", "T26", "T28"]
    }


@app.post("/v1/compliance/remediate", response_model=RemediationPlan, tags=["Remediation"])
def generate_remediation_plan(gap_input: ImpactAssessmentInput):
    """Takes a verified compliance gap and generates policy redlines (T23),

    Jira tickets and test cases (T24), vendor questionnaires (T25), and routes for approval (T26).
    """
    plan = remediation_agent.generate_remediation_plan(gap_input)
    PLANS_DB[plan.remediation_id] = plan
    remediation_agent.export_html_word_dossier(plan, DOSSIER_PATH)
    return plan


@app.get("/v1/compliance/remediate/{plan_id}", response_model=RemediationPlan, tags=["Remediation"])
def get_remediation_plan(plan_id: str):
    """Retrieves an existing remediation plan by its ID."""
    if plan_id not in PLANS_DB:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")
    return PLANS_DB[plan_id]


@app.post("/v1/compliance/remediate/{plan_id}/approve", tags=["Governance & Human Review"])
def record_human_approval(plan_id: str, approval: ApprovalRequest):
    """Records human review decision (CRO, CISO, GC sign-off) and updates evidence hash."""
    if plan_id not in PLANS_DB:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found. Please generate a new plan first via POST /v1/compliance/remediate.")

    plan = PLANS_DB[plan_id]
    try:
        updated_plan = review_engine.record_decision(
            plan=plan,
            reviewer_name=approval.reviewer_name,
            reviewer_role=approval.reviewer_role,
            decision=approval.decision,
            comments=approval.comments
        )
        
        if approval.decision == ReviewStatus.CHANGES_REQUESTED:
            # LangGraph revision loop: Incorporate feedback into tickets & redlines for Iteration #2
            for t in updated_plan.tickets:
                t.acceptance_criteria.append(f"Reviewer Revision ({approval.reviewer_role}): {approval.comments}")
            updated_plan.audit_hash = review_engine.compute_plan_hash(updated_plan)
            PLANS_DB[plan_id] = updated_plan
            remediation_agent.export_html_word_dossier(updated_plan, DOSSIER_PATH)
            return {
                "remediation_id": plan_id,
                "review_status": "CHANGES_REQUESTED",
                "iteration": 2,
                "evidence_hash": updated_plan.audit_hash,
                "feedback_incorporated": approval.comments,
                "message": f"Changes requested by {approval.reviewer_role}. Plan automatically re-drafted into Iteration #2."
            }

        PLANS_DB[plan_id] = updated_plan
        
        # Keep remediation_dossier.html synced with every approval!
        remediation_agent.export_html_word_dossier(updated_plan, DOSSIER_PATH)

        return {
            "remediation_id": plan_id,
            "review_status": updated_plan.review_status.value,
            "evidence_hash": updated_plan.audit_hash,
            "decisions_count": len(updated_plan.review_decisions),
            "message": f"Decision recorded successfully by {approval.reviewer_name} ({approval.reviewer_role})."
        }
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))


@app.get("/v1/compliance/remediate/{plan_id}/dossier", response_class=HTMLResponse, tags=["Assurance"])
def get_visual_dossier(plan_id: str):
    """Serves the interactive visual HTML/Word dossier with color-coded redlines and Task T29 audit trail."""
    if plan_id not in PLANS_DB:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found.")

    remediation_agent.export_html_word_dossier(PLANS_DB[plan_id], DOSSIER_PATH)
    with open(DOSSIER_PATH, "r", encoding="utf-8") as f:
        html_content = f.read()
    return html_content
