"""Silent 90-day shadow-run comparator generating SHA-256 signed CRO Scorecards."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from pydantic import BaseModel, Field


class ShadowRunComparison(BaseModel):
    window_days: int = Field(default=90, ge=1, le=365)
    complyr_detected_ids: list[str]
    manual_detected_ids: list[str]
    complyr_avg_hours_to_detect: float = Field(..., ge=0.0)
    manual_avg_hours_to_detect: float = Field(..., ge=0.0)
    complyr_verified_citation_pct: float = Field(..., ge=0.0, le=100.0)
    estimated_hours_saved: float = Field(default=0.0, ge=0.0)


class CROShadowScorecard(BaseModel):
    tenant_id: str
    window_days: int
    overlap_count: int
    complyr_only_catches: list[str]
    manual_only_misses: list[str]
    recall_vs_manual_pct: float
    speedup_factor: float | None
    complyr_verified_citation_pct: float
    estimated_hours_saved: float
    recommendation: str
    generated_at: str
    scorecard_sha256: str


def evaluate_shadow_run(tenant_id: str, comp: ShadowRunComparison) -> CROShadowScorecard:
    c_set = {x.strip() for x in comp.complyr_detected_ids if x.strip()}
    m_set = {x.strip() for x in comp.manual_detected_ids if x.strip()}
    overlap = c_set & m_set
    complyr_only = sorted(c_set - m_set)
    manual_only = sorted(m_set - c_set)

    recall = round((len(overlap) / len(m_set)) * 100.0, 2) if m_set else 100.0
    speedup = (
        round(comp.manual_avg_hours_to_detect / comp.complyr_avg_hours_to_detect, 2)
        if comp.complyr_avg_hours_to_detect > 0
        else None
    )

    if recall >= 95.0 and comp.complyr_verified_citation_pct >= 90.0:
        rec = "READY_FOR_PRODUCTION_CUTOVER"
    elif recall >= 80.0:
        rec = "EXTEND_SHADOW_TUNING"
    else:
        rec = "HOLD_REQUIRES_RULE_CALIBRATION"

    core = {
        "tenant_id": tenant_id,
        "window_days": comp.window_days,
        "overlap_count": len(overlap),
        "complyr_only_catches": complyr_only,
        "manual_only_misses": manual_only,
        "recall_vs_manual_pct": recall,
        "speedup_factor": speedup,
        "complyr_verified_citation_pct": round(comp.complyr_verified_citation_pct, 2),
        "estimated_hours_saved": round(comp.estimated_hours_saved, 2),
        "recommendation": rec,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    digest = hashlib.sha256(json.dumps(core, sort_keys=True).encode("utf-8")).hexdigest()
    return CROShadowScorecard(**core, scorecard_sha256=digest)
