"""FastAPI router for 90-Day Shadow Run & CRO Scorecard (/v1/shadow-run)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from .service import CROShadowScorecard, ShadowRunComparison, evaluate_shadow_run

router = APIRouter(prefix="/v1/shadow-run", tags=["90-Day Shadow Run"])


@router.post("/scorecard", response_model=CROShadowScorecard)
def compute_scorecard(payload: ShadowRunComparison, request: Request):
    tid = getattr(request.state, "tenant_id", None)
    if not isinstance(tid, str) or not tid.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required")
    return evaluate_shadow_run(tid.strip(), payload)
