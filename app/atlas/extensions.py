"""Atlas Intake Extensions (§8.1): semantic/vision extraction & verified reviewer RBAC."""
from __future__ import annotations

from typing import Any, Protocol

from pydantic import BaseModel, Field

ATLAS_REVIEWER_ROLES: frozenset[str] = frozenset({
    "COMPLIANCE_MANAGER",
    "CHIEF_RISK_OFFICER",
    "GENERAL_COUNSEL",
    "HEAD_OF_COMPLIANCE",
    "PLATFORM_ADMIN",
})


class ExtractedAtlasItem(BaseModel):
    item_type: str  # OBLIGATION | CONTROL | OWNER | SYSTEM | EVIDENCE
    title: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    source_page: int | None = None
    requires_human_review: bool = True


class SemanticVisionExtractor(Protocol):
    """Pluggable interface for approved semantic/vision extraction models."""

    def extract(self, content: bytes, *, mime_type: str, tenant_id: str) -> list[ExtractedAtlasItem]: ...


def verify_atlas_reviewer_roles(roles: list[str] | set[str] | frozenset[str]) -> bool:
    """Return True iff the caller holds at least one approved Atlas reviewer role."""
    normalized = {str(r).strip().upper() for r in roles if str(r).strip()}
    return bool(normalized & ATLAS_REVIEWER_ROLES)


def route_extraction_confidence(items: list[ExtractedAtlasItem], *, threshold: float = 0.85) -> dict[str, list[dict[str, Any]]]:
    """Partition extracted items into high-confidence draft vs mandatory-review queue."""
    auto_draft: list[dict[str, Any]] = []
    needs_review: list[dict[str, Any]] = []
    for item in items:
        dumped = item.model_dump()
        if item.confidence >= threshold and not item.requires_human_review:
            auto_draft.append(dumped)
        else:
            needs_review.append(dumped)
    return {"auto_draft": auto_draft, "needs_review": needs_review}
