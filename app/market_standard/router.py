"""FastAPI router for Complyr Market Standard (/v1/market-standard)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .service import ClauseTemplate, CohortSubmission, MarketStandardBenchmark, MarketStandardService


class OptOutUpdate(BaseModel):
    segment: str = Field(..., min_length=2, max_length=64)
    excluded: bool = True

router = APIRouter(prefix="/v1/market-standard", tags=["Market Standard"])


def _tenant_id(request: Request) -> str:
    tid = getattr(request.state, "tenant_id", None)
    if not isinstance(tid, str) or not tid.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required")
    return tid.strip()


def _svc(request: Request):
    svc = getattr(request.app.state, "market_standard_service", None)
    if svc is None:
        from .pg_service import PostgresMarketStandardService

        svc = PostgresMarketStandardService()
        request.app.state.market_standard_service = svc
    return svc


@router.post("/submissions")
def submit_metrics(payload: CohortSubmission, request: Request):
    return _svc(request).submit(_tenant_id(request), payload)


@router.get("/cohorts/{cohort}", response_model=MarketStandardBenchmark)
def get_cohort_benchmark(cohort: str, request: Request):
    _tenant_id(request)
    return _svc(request).benchmark(cohort)


@router.get("/clauses", response_model=list[ClauseTemplate])
def list_clauses(request: Request, cohort: str | None = Query(default=None)):
    _tenant_id(request)
    return _svc(request).list_clause_templates(cohort=cohort)


@router.get("/opt-outs")
def get_opt_outs(request: Request):
    return {"excluded_segments": _svc(request).get_opt_outs(_tenant_id(request))}


@router.put("/opt-outs")
def update_opt_out(payload: OptOutUpdate, request: Request):
    try:
        excluded = _svc(request).set_segment_opt_out(_tenant_id(request), payload.segment, excluded=payload.excluded)
        return {"excluded_segments": excluded}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
