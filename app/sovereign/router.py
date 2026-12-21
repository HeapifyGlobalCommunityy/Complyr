"""FastAPI router for Sovereign Deployment policy (/v1/sovereign)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from .config import LOCAL_MODEL_PROFILES, SovereignPolicy, resolve_sovereign_policy

router = APIRouter(prefix="/v1/sovereign", tags=["Sovereign Deployment"])


@router.get("/policy", response_model=SovereignPolicy)
def get_sovereign_policy(
    tier: str | None = Query(default=None),
    model_alias: str | None = Query(default=None),
):
    try:
        return resolve_sovereign_policy(tier=tier, model_alias=model_alias)  # type: ignore[arg-type]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/models")
def list_private_models():
    return {"models": LOCAL_MODEL_PROFILES}
