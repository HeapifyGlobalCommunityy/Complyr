"""Deterministic, explainable continuous vendor risk assessment (LSP, DLA, Cloud, KYC, Collections).

Reuses ``FabricVendor`` and ``FabricDataFlow`` from ``app.obligation_graph.models``
so there is a single source of truth for vendor posture and data lineage.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from app.obligation_graph.models import FabricDataFlow, FabricVendor
from app.obligation_graph.service import INDIA_REGIONS


class VendorRiskFinding(BaseModel):
    code: str
    severity: str  # LOW | MEDIUM | HIGH | CRITICAL
    points: int
    message: str


class VendorRiskReport(BaseModel):
    vendor_id: str
    vendor_key: str
    name: str
    vendor_type: str
    risk_score: int = Field(..., ge=0, le=100)
    risk_band: str  # LOW | MEDIUM | HIGH | CRITICAL
    findings: list[VendorRiskFinding]
    recommended_actions: list[str]
    human_review_required: bool
    assessed_at: str
    report_sha256: str


def _parse_iso_date(val: Any) -> date | None:
    if not val or not isinstance(val, str):
        return None
    try:
        return date.fromisoformat(val[:10])
    except ValueError:
        return None


def assess_vendor_risk(
    vendor: FabricVendor,
    data_flows: list[FabricDataFlow],
    *,
    as_of_date: date | None = None,
) -> VendorRiskReport:
    """Compute a transparent, factor-attributed vendor risk score from live fabric state."""
    today = as_of_date or datetime.now(timezone.utc).date()
    findings: list[VendorRiskFinding] = []
    actions: list[str] = []
    score = 0

    def add(code: str, severity: str, points: int, message: str, action: str) -> None:
        nonlocal score
        findings.append(VendorRiskFinding(code=code, severity=severity, points=points, message=message))
        actions.append(action)
        score += points

    # 1. Base vendor risk tier
    tier = (vendor.risk_tier or "MEDIUM").upper()
    if tier == "CRITICAL":
        score += 35
    elif tier == "HIGH":
        score += 20
    elif tier == "MEDIUM":
        score += 10

    # 2. Data localization status
    loc = (vendor.data_localization_status or "UNKNOWN").upper()
    if loc != "INDIA_VERIFIED":
        add(
            "MISSING_INDIA_LOCALIZATION",
            "HIGH",
            25,
            f"Data localization status is '{loc}' (not INDIA_VERIFIED).",
            "Collect India data-residency architecture diagram and cloud region attestation.",
        )

    # 3. Security attestation status & expiry
    att = (vendor.attestation_status or "PENDING").upper()
    if att != "VERIFIED":
        add(
            "PENDING_ATTESTATION",
            "HIGH",
            20,
            f"Security attestation status is '{att}'.",
            "Request current SOC 2 Type II / ISO 27001 attestation and vendor due-diligence pack.",
        )

    meta = vendor.metadata_json or {}
    expiry = _parse_iso_date(meta.get("attestation_expires_at"))
    if expiry is not None and expiry < today:
        add(
            "EXPIRED_ATTESTATION",
            "CRITICAL",
            30,
            f"Attestation expired on {expiry.isoformat()}.",
            "Suspend new data onboarding or obtain immediate renewal attestation and CRO waiver.",
        )

    # 4. Linked data flows (non-India residency & encryption)
    for flow in data_flows:
        region = (flow.residency_region or "").lower()
        if region not in INDIA_REGIONS:
            add(
                "NON_INDIA_DATA_FLOW",
                "CRITICAL",
                30,
                f"Flow '{flow.flow_id}' ({flow.source_system} -> {flow.destination_system}) resides in '{flow.residency_region}'.",
                "Migrate data flow to an approved India region and update vendor contract clause.",
            )
        if not flow.encrypted:
            add(
                "UNENCRYPTED_DATA_FLOW",
                "HIGH",
                20,
                f"Flow '{flow.flow_id}' is marked unencrypted.",
                "Enforce TLS 1.2+/1.3 in transit and AES-256 encryption at rest.",
            )

    score = min(100, score)
    if score >= 75:
        band = "CRITICAL"
    elif score >= 50:
        band = "HIGH"
    elif score >= 25:
        band = "MEDIUM"
    else:
        band = "LOW"

    assessed_at = datetime.now(timezone.utc).isoformat()
    core = {
        "vendor_id": vendor.vendor_id,
        "vendor_key": vendor.vendor_key,
        "name": vendor.name,
        "vendor_type": vendor.vendor_type,
        "risk_score": score,
        "risk_band": band,
        "findings": [f.model_dump() for f in findings],
        "recommended_actions": actions,
        "human_review_required": band in {"HIGH", "CRITICAL"},
        "assessed_at": assessed_at,
    }
    digest = hashlib.sha256(json.dumps(core, sort_keys=True).encode("utf-8")).hexdigest()
    return VendorRiskReport(**core, report_sha256=digest)
