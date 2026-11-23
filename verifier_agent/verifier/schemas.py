from __future__ import annotations
from datetime import date
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class OutputType(str, Enum):
    check = "check"
    explain = "explain"
    evidence = "evidence"
    change = "change"
    mapping = "mapping"
    obligation = "obligation"


class Verdict(str, Enum):
    verified = "verified"
    partially_verified = "partially_verified"
    failed = "failed"
    needs_human = "needs_human"


class Action(str, Enum):
    pass_ = "pass"
    repair = "repair"
    block = "block"
    escalate = "escalate"


class ClaimStatus(str, Enum):
    supported = "supported"
    contradicted = "contradicted"
    not_found = "not_found"


class Citation(BaseModel):
    document_id: str
    clause_id: str
    quote: str | None = None
    page: int | None = None
    effective_date: date | None = None


class VerifyRequest(BaseModel):
    output_type: OutputType
    content: str                                   # the generated answer
    citations: list[Citation] = Field(default_factory=list)
    # optional context:
    #   source_text: the user's policy/journey text (for check())
    #   tenant_profile: {"layer": "...", "products": [...], "uses_outsourcing": bool}
    #   mapped_entities: [{"type": "vendor", "id": "..."}]
    #   artefacts: [{"id","sha256","stored_sha256","timestamp"}], period: {"start","end"}
    context: dict[str, Any] = Field(default_factory=dict)


class CitationResult(BaseModel):
    document_id: str
    clause_id: str
    ok: bool
    quote_score: float | None = None
    issues: list[str] = Field(default_factory=list)   # e.g. SUPERSEDED, QUOTE_MISMATCH
    hard_failure: bool = False


class ClaimResult(BaseModel):
    text: str
    kind: str                                       # regulatory | tenant_fact
    status: ClaimStatus
    document_id: str | None = None
    clause_id: str | None = None
    reason: str = ""


class VerificationResult(BaseModel):
    id: str | None = None
    verdict: Verdict
    action: Action
    confidence: float
    citation_results: list[CitationResult] = Field(default_factory=list)
    claim_results: list[ClaimResult] = Field(default_factory=list)
    failed_checks: list[str] = Field(default_factory=list)
    citation_coverage: float = 0.0        # share of regulatory claims with a verified source
    human_review_required: bool = False
    created_at: str | None = None         # UTC ISO timestamp
    sha256: str | None = None             # hash of this result (hash-logged, brief 12.6)
    attempts: int = 1
    latency_ms: int = 0
    model_versions: dict[str, str] = Field(default_factory=dict)
