"""FastAPI router for KYC, V-CIP & AML Intelligence (/v1/kyc)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from .service import (
    AML_SCENARIO_LIBRARY,
    AMLScenario,
    KYCCaseFile,
    KYCCaseFileRequest,
    KYCDriftRequest,
    KYCDriftResult,
    PeriodicReviewRequest,
    PeriodicReviewResult,
    SanctionsScreenRequest,
    SanctionsScreenResult,
    VCIPAssuranceResult,
    VCIPCheckRequest,
    assess_vcip_controls,
    build_kyc_case_file,
    calculate_periodic_review,
    detect_kyc_drift,
    orchestrate_sanctions_screening,
)

router = APIRouter(prefix="/v1/kyc", tags=["KYC / V-CIP / AML"])


def _tenant_id(request: Request) -> str:
    tid = getattr(request.state, "tenant_id", None)
    if not isinstance(tid, str) or not tid.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required")
    return tid.strip()


@router.post("/vcip/check", response_model=VCIPAssuranceResult)
def vcip_check_endpoint(payload: VCIPCheckRequest, request: Request):
    _tenant_id(request)
    return assess_vcip_controls(payload)


@router.post("/periodic-review", response_model=PeriodicReviewResult)
def periodic_review_endpoint(payload: PeriodicReviewRequest, request: Request):
    _tenant_id(request)
    return calculate_periodic_review(payload)


@router.get("/aml/scenarios", response_model=list[AMLScenario])
def list_aml_scenarios_endpoint(request: Request):
    _tenant_id(request)
    return list(AML_SCENARIO_LIBRARY)


@router.post("/sanctions/screen", response_model=SanctionsScreenResult)
def sanctions_screen_endpoint(payload: SanctionsScreenRequest, request: Request):
    _tenant_id(request)
    provider = getattr(request.app.state, "sanctions_provider", None)
    return orchestrate_sanctions_screening(payload, provider=provider)


@router.post("/drift/check", response_model=KYCDriftResult)
def kyc_drift_check_endpoint(payload: KYCDriftRequest, request: Request):
    _tenant_id(request)
    return detect_kyc_drift(payload)


@router.post("/case-files", response_model=KYCCaseFile, status_code=201)
def create_case_file_endpoint(payload: KYCCaseFileRequest, request: Request):
    tenant_id = _tenant_id(request)
    return build_kyc_case_file(tenant_id, payload)
