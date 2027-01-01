"""Production adapters for the persisted ingestion corpus and the real VerifierAgent."""
from __future__ import annotations

import json
import os
from typing import Any

import httpx
from sqlalchemy import desc, select

from app.models import DocumentVersion
from app.semantic_diff.models import SemanticDiffItem, SemanticDiffJob
from verifier_agent.verifier.ports import Clause, Document


def serialize_version(version: DocumentVersion) -> dict[str, Any]:
    document = version.document
    return {
        "document_id": str(document.id),
        "version_id": version.id,
        "title": document.title,
        "content_hash": version.sha256,
        "artifact_ref": f"object://{version.object_key}",
        "source_url": document.source_url,
        "publication_date": version.publication_date.isoformat() if version.publication_date else None,
        "page_count": version.page_count,
        "valid": bool(version.normalized_text.strip()),
    }


def serialize_diff_job(job: SemanticDiffJob) -> dict[str, Any]:
    changes = []
    for item in job.items:
        citation = f"corpus:{job.new_version_id}#{item.clause_reference}"
        changes.append({
            "change_id": str(item.id),
            "change_category": item.change_category,
            "modality_shift": item.modality_shift,
            "clause_reference": item.clause_reference,
            "title": item.title,
            "summary": item.summary,
            "details": item.details,
            "base_text_span": item.base_text_span,
            "base_page": item.base_page,
            "new_text_span": item.new_text_span,
            "new_page": item.new_page,
            "confidence_score": item.confidence_score,
            "requires_human_review": item.requires_human_review,
            "citation": citation,
            "document_id": str(job.new_version_id),
            "clause_id": item.clause_reference,
        })
    return {
        "job_id": job.id,
        "base_version_id": job.base_version_id,
        "new_version_id": job.new_version_id,
        "status": job.status,
        "model_used": job.model_used,
        "changes": changes,
        "review_required": job.status == "REVIEW_REQUIRED" or any(
            change["requires_human_review"] for change in changes
        ),
        "reason": job.error_message,
    }


class SqlAlchemyCorpusRepo:
    """Read-only Verifier corpus backed by ingestion and semantic-diff tables."""

    def __init__(self, session_factory=None):
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        self.session_factory = session_factory

    async def get_document(self, document_id: str) -> Document | None:
        try:
            version_id = int(document_id)
        except (TypeError, ValueError):
            return None
        with self.session_factory() as session:
            version = session.get(DocumentVersion, version_id)
            if not version:
                return None
            latest = session.scalar(
                select(DocumentVersion.id)
                .where(DocumentVersion.document_id == version.document_id)
                .order_by(desc(DocumentVersion.fetched_at), desc(DocumentVersion.id))
                .limit(1)
            )
            status = "active" if latest == version.id else "superseded"
            return Document(
                id=str(version.id), status=status, effective_date=version.publication_date,
                superseded_by=str(latest) if latest and latest != version.id else None,
            )

    async def get_clause(self, document_id: str, clause_id: str) -> Clause | None:
        try:
            version_id = int(document_id)
        except (TypeError, ValueError):
            return None
        with self.session_factory() as session:
            item = session.scalar(
                select(SemanticDiffItem)
                .join(SemanticDiffJob, SemanticDiffItem.job_id == SemanticDiffJob.id)
                .where(
                    SemanticDiffJob.new_version_id == version_id,
                    SemanticDiffItem.clause_reference == clause_id,
                )
                .order_by(desc(SemanticDiffItem.id))
                .limit(1)
            )
            if not item:
                return None
            return Clause(
                id=clause_id, document_id=str(version_id), text=item.new_text_span,
                page=item.new_page, applicability=item.details.get("applicability", {}),
            )


class ProfileTenantGraphRepo:
    """Tenant entity boundary derived from the profile supplied to the assessment."""

    def __init__(self, tenant_id: str, profile: dict[str, Any]):
        self.tenant_id = tenant_id
        self.entities = {
            (str(entity.get("type")), str(entity.get("id")))
            for entity in profile.get("entities", []) if entity.get("type") and entity.get("id")
        }

    async def entity_exists(self, tenant_id: str, entity_type: str, entity_id: str) -> bool:
        return tenant_id == self.tenant_id and (entity_type, entity_id) in self.entities


class OpenAICompatibleVerifierLLM:
    """Independent JSON LLM client used by the real VerifierAgent."""

    def __init__(self):
        self.api_key = os.getenv("VERIFIER_API_KEY") or os.getenv("NVIDIA_API_KEY")
        self.base_url = os.getenv("VERIFIER_BASE_URL") or os.getenv(
            "NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"
        )
        self.model_name = os.getenv("VERIFIER_MODEL", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")
        generator_model = os.getenv("NEMOTRON_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
        if not self.api_key or self.api_key == "your_nvidia_api_key_here":
            raise RuntimeError("VERIFIER_API_KEY (or NVIDIA_API_KEY) is required for claim verification")
        if self.model_name == generator_model:
            raise RuntimeError("VERIFIER_MODEL must differ from the semantic-diff generator model")

    async def complete_json(self, system: str, user: str) -> dict:
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(
                f"{self.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model_name,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                },
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            return json.loads(content)


class UnavailableVerifierLLM:
    """Marker used only when running the real verifier's deterministic layer."""

    model_name = "unavailable/deterministic-layer-only"

    async def complete_json(self, system: str, user: str) -> dict:
        raise RuntimeError("Verifier claim model is unavailable")


class NullVerificationStore:
    """No-op optional store; workflow persistence remains the system of record."""

    async def save(self, tenant_id: str, request: Any, result: Any) -> str:
        return result.sha256 or ""

    async def get(self, tenant_id: str, verification_id: str) -> Any | None:
        return None
