"""FastAPI router exposing Privacy RAG (PRAG) & Dual-Rail Reasoning endpoints."""
from __future__ import annotations

import os
import secrets
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.config import settings
from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.ports import (
    NemotronLLMClient,
    PostgresCorpusRepo,
    PostgresTenantGraphRepo,
    PostgresVerificationStore,
)
from verifier_agent.verifier.schemas import OutputType

from .dual_rail import DualRailPipeline
from .ner import build_default_ner_backend
from .policy import DataZone, Purpose, evaluate_access
from .redactor import PIIRedactor
from .retriever import PostgresRegulatoryCorpusSource, SegregatedRetriever

router = APIRouter(prefix="/v1/prag", tags=["Privacy RAG & Dual-Rail"])

_default_redactor = PIIRedactor(
    secret_key=os.getenv("PRAG_REDACTION_SECRET") or secrets.token_hex(32),
    ner_backend=build_default_ner_backend(),
    ner_min_score=float(os.getenv("PRAG_NER_MIN_SCORE", "0.55")),
)


class RedactRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=50000)


class RedactResponse(BaseModel):
    redacted_text: str
    counts: dict[str, int]
    total_redacted: int


class RetrieveRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=2000)
    purpose: Purpose
    zones: list[DataZone] = Field(default_factory=lambda: [DataZone.REGULATORY_CORPUS])
    limit_per_zone: int = Field(default=5, ge=1, le=20)


class ReasonRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=4000)
    purpose: Purpose
    zones: list[DataZone] = Field(
        default_factory=lambda: [DataZone.REGULATORY_CORPUS, DataZone.INTERNAL_POLICY]
    )
    output_type: OutputType = OutputType.check
    tenant_profile: dict[str, Any] | None = None
    limit_per_zone: int = Field(default=5, ge=1, le=20)


def _auth_context(request: Request) -> tuple[str, set[str]]:
    tid = getattr(request.state, "tenant_id", None)
    if not isinstance(tid, str) or not tid.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required")
    scopes = set(getattr(request.state, "api_key_scopes", None) or getattr(request.state, "scopes", None) or ())
    return tid.strip(), scopes


def _get_pipeline(request: Request) -> DualRailPipeline:
    pipeline = getattr(request.app.state, "prag_pipeline", None)
    if pipeline is not None:
        return pipeline
    verifier = getattr(request.app.state, "verifier", None) or VerifierAgent(
        corpus=PostgresCorpusRepo(),
        graph=PostgresTenantGraphRepo(),
        llm=NemotronLLMClient(),
        store=PostgresVerificationStore(),
    )
    retriever = SegregatedRetriever(
        regulatory_source=PostgresRegulatoryCorpusSource(),
        tenant_source=None,
        redactor=_default_redactor,
    )
    return DualRailPipeline(retriever=retriever, verifier=verifier, redactor=_default_redactor)


@router.post("/redact", response_model=RedactResponse)
def redact_pii_endpoint(payload: RedactRequest, request: Request):
    _auth_context(request)
    res = _default_redactor.redact(payload.text)
    return RedactResponse(
        redacted_text=res.redacted_text,
        counts=res.counts,
        total_redacted=res.total_redacted,
    )


@router.post("/retrieve")
def retrieve_endpoint(payload: RetrieveRequest, request: Request):
    tenant_id, scopes = _auth_context(request)
    decision = evaluate_access(
        tenant_id=tenant_id,
        caller_scopes=scopes,
        purpose=payload.purpose,
        requested_zones=payload.zones,
    )
    if not decision.is_allowed:
        raise HTTPException(status_code=403, detail={"denied_zones": decision.denied_zones})

    pipeline = _get_pipeline(request)
    red_query = _default_redactor.redact(payload.query)
    reg_passages, tenant_passages, red_counts = pipeline._retriever.retrieve(
        decision,
        red_query.redacted_text,
        limit_per_zone=payload.limit_per_zone,
    )
    merged_redaction_counts = dict(red_query.counts)
    for k, v in red_counts.items():
        merged_redaction_counts[k] = merged_redaction_counts.get(k, 0) + v
    return {
        "tenant_id": decision.tenant_id,
        "purpose": decision.purpose.value,
        "allowed_zones": [z.value for z in decision.allowed_zones],
        "denied_zones": decision.denied_zones,
        "redaction_counts": merged_redaction_counts,
        "regulatory_passages": [asdict(p) for p in reg_passages],
        "tenant_passages": [asdict(p) for p in tenant_passages],
    }


@router.post("/reason")
async def dual_rail_reason_endpoint(payload: ReasonRequest, request: Request):
    tenant_id, scopes = _auth_context(request)
    pipeline = _get_pipeline(request)
    has_key = bool(settings.nvidia_api_key and settings.nvidia_api_key != "your_nvidia_api_key_here")
    result = await pipeline.run(
        tenant_id=tenant_id,
        caller_scopes=scopes,
        purpose=payload.purpose,
        query=payload.query,
        requested_zones=payload.zones,
        output_type=payload.output_type,
        tenant_profile=payload.tenant_profile,
        limit_per_zone=payload.limit_per_zone,
        skip_claims=not has_key,
    )
    if result.status.value == "DENIED":
        raise HTTPException(status_code=403, detail=asdict(result))
    return asdict(result)
