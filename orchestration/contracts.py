from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, NotRequired, TypedDict

from pydantic import BaseModel, Field


SCHEMA_VERSION = "1.0"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class ApplicabilityDecision(str, Enum):
    APPLICABLE = "APPLICABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNKNOWN = "UNKNOWN"


class VerificationDecision(str, Enum):
    VERIFIED = "VERIFIED"
    FAILED_VERIFICATION = "FAILED_VERIFICATION"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class ApprovalDecision(BaseModel):
    decision: Literal["APPROVED", "REJECTED", "CHANGES_REQUESTED"]
    reviewer_id: str = Field(min_length=1)
    reviewer_role: str = Field(min_length=1)
    authenticated: bool
    comments: str = ""
    decided_at: str = Field(default_factory=utcnow)


class RegulatoryState(TypedDict):
    schema_version: str
    workflow_id: str
    idempotency_key: str
    document: dict[str, Any]
    previous_document: NotRequired[dict[str, Any] | None]
    dispatch_targets: NotRequired[list[dict[str, Any]]]
    dispatch: NotRequired[list[dict[str, Any]]]
    ingestion: NotRequired[dict[str, Any]]
    diff: NotRequired[dict[str, Any]]
    verification: NotRequired[dict[str, Any]]
    verified_change_event: NotRequired[dict[str, Any]]
    status: str
    audit: list[dict[str, Any]]
    error: NotRequired[dict[str, Any]]
    decision_gates: NotRequired[dict[str, Any]]


class AssessmentState(TypedDict):
    schema_version: str
    workflow_id: str
    tenant_id: str
    idempotency_key: str
    verified_change_event: dict[str, Any]
    nbfc_profile: dict[str, Any]
    regulation: dict[str, Any]
    applicability: NotRequired[dict[str, Any]]
    impact: NotRequired[dict[str, Any]]
    verification: NotRequired[dict[str, Any]]
    remediation: NotRequired[dict[str, Any]]
    approval: NotRequired[dict[str, Any]]
    closure: NotRequired[dict[str, Any]]
    status: str
    audit: list[dict[str, Any]]
    error: NotRequired[dict[str, Any]]
    decision_gates: NotRequired[dict[str, Any]]


def audit_event(state: dict[str, Any], event: str, **details: Any) -> list[dict[str, Any]]:
    return [*state.get("audit", []), {
        "at": utcnow(), "event": event, "workflow_id": state["workflow_id"],
        "tenant_id": state.get("tenant_id"), "details": details,
    }]
