"""Segregated, purpose-bound retriever keeping regulatory corpus & tenant data apart."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol

from .policy import AccessDecision, DataZone
from .redactor import PIIRedactor


@dataclass(frozen=True)
class RetrievedPassage:
    """Single retrieved passage carrying full provenance and zone label."""
    passage_id: str
    zone: DataZone
    document_id: str
    clause_id: str
    text: str
    page: int | None = None
    score: float = 0.0
    sha256: str = ""
    redacted: bool = False
    redaction_counts: dict[str, int] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class RegulatoryCorpusSource(Protocol):
    """Canonical, non-tenant regulatory text (RBI circulars, Master Directions)."""
    def search(self, query: str, *, limit: int = 5) -> list[RetrievedPassage]: ...


class TenantDocumentSource(Protocol):
    """Strictly tenant-scoped internal policies and sensitive evidence."""
    def search(
        self,
        tenant_id: str,
        zone: DataZone,
        query: str,
        *,
        limit: int = 5,
    ) -> list[RetrievedPassage]: ...


class PostgresRegulatoryCorpusSource:
    """Production RegulatoryCorpusSource backed by PostgreSQL text_chunks FTS."""

    def __init__(self, session_factory=None):
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        self._session_factory = session_factory

    def search(self, query: str, *, limit: int = 5) -> list[RetrievedPassage]:
        from sqlalchemy import desc, func, select
        from app.models import Document, DocumentVersion, TextChunk

        if not query or not query.strip():
            return []

        with self._session_factory() as session:
            tsq = func.plainto_tsquery("english", query)
            rank = func.ts_rank(TextChunk.search_vector, tsq)
            rows = session.execute(
                select(TextChunk, DocumentVersion, Document, rank.label("rank"))
                .join(DocumentVersion, TextChunk.version_id == DocumentVersion.id)
                .join(Document, DocumentVersion.document_id == Document.id)
                .where(TextChunk.search_vector.op("@@")(tsq))
                .order_by(desc(rank))
                .limit(limit)
            ).all()
            return [
                RetrievedPassage(
                    passage_id=f"reg:{doc.id}:{chunk.id}",
                    zone=DataZone.REGULATORY_CORPUS,
                    document_id=str(doc.id),
                    clause_id=str(chunk.id),
                    text=chunk.content,
                    page=chunk.page_number,
                    score=float(score),
                    sha256=version.sha256,
                    metadata={"title": doc.title, "source_url": doc.source_url},
                )
                for chunk, version, doc, score in rows
            ]


class SegregatedRetriever:
    """Executes policy-bound retrieval across segregated regulatory and tenant stores.

    Guarantees:
    1. Only queries zones authorized in ``decision.allowed_zones``.
    2. Never mixes regulatory and tenant stores in the same query.
    3. Automatically redacts PII from every passage in ``decision.redaction_zones``.
    4. Fails closed on tenant mismatch inside returned tenant passages.
    """

    def __init__(
        self,
        regulatory_source: RegulatoryCorpusSource,
        tenant_source: TenantDocumentSource | None = None,
        redactor: PIIRedactor | None = None,
    ):
        self._reg = regulatory_source
        self._tenant = tenant_source
        self._redactor = redactor or PIIRedactor.from_env()

    def retrieve(
        self,
        decision: AccessDecision,
        query: str,
        *,
        limit_per_zone: int = 5,
    ) -> tuple[list[RetrievedPassage], list[RetrievedPassage], dict[str, int]]:
        """Return ``(regulatory_passages, tenant_passages, aggregate_redaction_counts)``."""
        reg_results: list[RetrievedPassage] = []
        tenant_results: list[RetrievedPassage] = []
        total_counts: dict[str, int] = {}

        if DataZone.REGULATORY_CORPUS in decision.allowed_zones:
            reg_results = list(self._reg.search(query, limit=limit_per_zone))

        for zone in decision.allowed_zones:
            if zone == DataZone.REGULATORY_CORPUS:
                continue
            if self._tenant is None:
                continue
            raw_items = self._tenant.search(decision.tenant_id, zone, query, limit=limit_per_zone)
            for item in raw_items:
                # Defense-in-depth: reject any passage tagged with a different tenant
                owner = item.metadata.get("tenant_id")
                if owner is not None and owner != decision.tenant_id:
                    continue

                if zone in decision.redaction_zones:
                    red = self._redactor.redact(item.text)
                    for k, v in red.counts.items():
                        total_counts[k] = total_counts.get(k, 0) + v
                    digest = hashlib.sha256(red.redacted_text.encode("utf-8")).hexdigest()
                    tenant_results.append(
                        RetrievedPassage(
                            passage_id=item.passage_id,
                            zone=zone,
                            document_id=item.document_id,
                            clause_id=item.clause_id,
                            text=red.redacted_text,
                            page=item.page,
                            score=item.score,
                            sha256=digest,
                            redacted=red.had_pii,
                            redaction_counts=red.counts,
                            metadata={k: v for k, v in item.metadata.items() if k != "raw_content"},
                        )
                    )
                else:
                    tenant_results.append(item)

        return reg_results, tenant_results, total_counts
