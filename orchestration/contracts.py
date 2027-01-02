from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, NotRequired, TypedDict

from pydantic import BaseModel, Field


SCHEMA_VERSION = "1.0"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_regulatory_run(document: dict[str, Any], previous_document=None, dispatch_targets=None):
    """Shared identity/state contract for API requests and transactional ingestion."""
    identity = {"document": document.get("content_hash"),
                "previous": (previous_document or {}).get("content_hash")}
    if document.get("ingestion_mode") == "persisted":
        # Real corpus execution must not collide with legacy caller-supplied findings.
        identity.update(ingestion_mode="persisted", document_id=str(document["document_id"]),
                        version_id=str(document["version_id"]))
    idem = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()
    return {"schema_version": SCHEMA_VERSION, "workflow_id": f"reg-{uuid.uuid4()}",
            "idempotency_key": idem, "document": document, "previous_document": previous_document,
            "dispatch_targets": dispatch_targets or [], "status": "RUNNING", "audit": []}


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
    integration: NotRequired[dict[str, Any]]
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
