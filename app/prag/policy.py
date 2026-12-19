"""Policy-Based Access Control (PBAC) & purpose-bound zone segregation for PRAG."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import AbstractSet, Iterable


class DataZone(str, Enum):
    """Logical data segregation zones (Principle #5: Data stays inside boundary)."""
    REGULATORY_CORPUS = "REGULATORY_CORPUS"     # Public canonical RBI / regulatory text
    INTERNAL_POLICY = "INTERNAL_POLICY"         # Tenant policies, SOPs, vendor contracts
    SENSITIVE_EVIDENCE = "SENSITIVE_EVIDENCE"   # Tenant audit files, V-CIP & KYC evidence
    CUSTOMER_DATA = "CUSTOMER_DATA"             # Borrower records (strictly restricted)


class Purpose(str, Enum):
    """Explicit processing purposes required for every PRAG retrieval/reasoning request."""
    REGULATORY_QA = "REGULATORY_QA"
    COMPLIANCE_CHECK = "COMPLIANCE_CHECK"
    IMPACT_ANALYSIS = "IMPACT_ANALYSIS"
    REMEDIATION_DRAFTING = "REMEDIATION_DRAFTING"
    AUDIT_EXPORT = "AUDIT_EXPORT"


@dataclass(frozen=True)
class ZonePolicy:
    required_scope: str
    requires_redaction: bool = True


# Deny-by-default matrix: only explicitly listed (Purpose, DataZone) pairs are permitted.
_POLICY_MATRIX: dict[Purpose, dict[DataZone, ZonePolicy]] = {
    Purpose.REGULATORY_QA: {
        DataZone.REGULATORY_CORPUS: ZonePolicy(required_scope="documents:read", requires_redaction=False),
    },
    Purpose.COMPLIANCE_CHECK: {
        DataZone.REGULATORY_CORPUS: ZonePolicy(required_scope="documents:read", requires_redaction=False),
        DataZone.INTERNAL_POLICY: ZonePolicy(required_scope="prag:read", requires_redaction=True),
    },
    Purpose.IMPACT_ANALYSIS: {
        DataZone.REGULATORY_CORPUS: ZonePolicy(required_scope="documents:read", requires_redaction=False),
        DataZone.INTERNAL_POLICY: ZonePolicy(required_scope="prag:read", requires_redaction=True),
        DataZone.SENSITIVE_EVIDENCE: ZonePolicy(required_scope="remediation:read", requires_redaction=True),
    },
    Purpose.REMEDIATION_DRAFTING: {
        DataZone.REGULATORY_CORPUS: ZonePolicy(required_scope="documents:read", requires_redaction=False),
        DataZone.INTERNAL_POLICY: ZonePolicy(required_scope="prag:read", requires_redaction=True),
    },
    Purpose.AUDIT_EXPORT: {
        DataZone.REGULATORY_CORPUS: ZonePolicy(required_scope="documents:read", requires_redaction=False),
        DataZone.INTERNAL_POLICY: ZonePolicy(required_scope="prag:read", requires_redaction=True),
        DataZone.SENSITIVE_EVIDENCE: ZonePolicy(required_scope="remediation:read", requires_redaction=True),
    },
}


@dataclass(frozen=True)
class AccessDecision:
    tenant_id: str
    purpose: Purpose
    allowed_zones: tuple[DataZone, ...] = field(default_factory=tuple)
    denied_zones: dict[str, str] = field(default_factory=dict)
    redaction_zones: tuple[DataZone, ...] = field(default_factory=tuple)

    @property
    def is_allowed(self) -> bool:
        return len(self.allowed_zones) > 0


def evaluate_access(
    *,
    tenant_id: str,
    caller_scopes: AbstractSet[str],
    purpose: Purpose,
    requested_zones: Iterable[DataZone],
) -> AccessDecision:
    """Evaluate deny-by-default PBAC for a PRAG request.

    - Rejects empty/whitespace ``tenant_id``.
    - Enforces purpose-to-zone allowlist (``CUSTOMER_DATA`` is never permitted
      in LLM retrieval/reasoning zones).
    - Requires the matching scope for every requested zone.
    """
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("Authenticated non-empty tenant_id is required")

    purpose_rules = _POLICY_MATRIX.get(purpose, {})
    allowed: list[DataZone] = []
    redact: list[DataZone] = []
    denied: dict[str, str] = {}

    seen: set[DataZone] = set()
    for zone in requested_zones:
        if zone in seen:
            continue
        seen.add(zone)

        if zone == DataZone.CUSTOMER_DATA:
            denied[zone.value] = "CUSTOMER_DATA is segregated and prohibited from LLM retrieval"
            continue

        rule = purpose_rules.get(zone)
        if rule is None:
            denied[zone.value] = f"Zone '{zone.value}' is not permitted for purpose '{purpose.value}'"
            continue

        if rule.required_scope not in caller_scopes:
            denied[zone.value] = f"Missing required scope '{rule.required_scope}'"
            continue

        allowed.append(zone)
        if rule.requires_redaction:
            redact.append(zone)

    return AccessDecision(
        tenant_id=tenant_id.strip(),
        purpose=purpose,
        allowed_zones=tuple(allowed),
        denied_zones=denied,
        redaction_zones=tuple(redact),
    )
