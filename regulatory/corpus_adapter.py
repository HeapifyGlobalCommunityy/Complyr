from __future__ import annotations

import re

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Document, DocumentVersion, TextChunk
from regulatory.repositories import InMemoryRegulationRepo
from verifier_agent.verifier.ports import Clause, Document as VerifierDocument


class AppCorpusRepo:
    """Tenant-scoped verifier port over the real document/version/chunk tables."""

    def __init__(self, tenant_id: str, regulations: InMemoryRegulationRepo, session_factory=None):
        self.tenant_id = tenant_id
        self.regulations = regulations
        self.session_factory = session_factory or SessionLocal

    def _regulation_for_ref(self, document_id: str):
        if not document_id.startswith("rbi:"):
            return None
        return self.regulations.get_regulation(self.tenant_id, document_id)

    async def get_document(self, document_id: str) -> VerifierDocument | None:
        regulation = self._regulation_for_ref(document_id)
        if regulation is None:
            return None
        return VerifierDocument(
            id=regulation.id,
            status=regulation.status.value,
            effective_date=regulation.publication_date,
            superseded_by=f"rbi:{document_id.split('-v')[0][4:]}-v{regulation.superseded_by}"
            if regulation.superseded_by else None,
        )

    async def get_clause(self, document_id: str, clause_id: str) -> Clause | None:
        regulation = self._regulation_for_ref(document_id)
        if regulation is None or not clause_id.isdigit():
            return None
        match = re.fullmatch(r"rbi:(\d+)-v(\d+)", regulation.id)
        if not match:
            return None
        doc_id = int(match.group(1))
        # The API version maps to a stored database version using the registration record's hash.
        with self.session_factory() as session:
            stored_version = session.scalar(select(DocumentVersion).where(
                DocumentVersion.document_id == doc_id,
                DocumentVersion.sha256 == regulation.content_hash,
            ))
            if stored_version is None:
                return None
            chunk = session.scalar(select(TextChunk).where(
                TextChunk.version_id == stored_version.id,
                TextChunk.id == int(clause_id),
            ))
            if chunk is None:
                return None
            return Clause(
                id=str(chunk.id), document_id=regulation.id, text=chunk.content,
                page=chunk.page_number,
            )
