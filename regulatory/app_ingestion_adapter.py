from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Callable
from urllib.parse import quote, urlparse

import httpx
from sqlalchemy import desc, select

from app.crawler import Candidate, process_pdf_content
from app.db import SessionLocal
from app.extract import normalize
from app.models import Document, DocumentVersion, TextChunk
from regulatory.ingestion_service import IngestionService
from regulatory.models import (
    Obligation,
    Regulation,
    RegulationClause,
    RegulationStatus,
    RegulationType,
    SourceSpan,
)
from regulatory.repositories import InMemoryRegulationRepo
from regulatory.source_spans import exact_span, obligation_spans

FetchResult = tuple[bytes, str]
Fetcher = Callable[[str], FetchResult]


def http_fetcher(url: str) -> FetchResult:
    """Runtime fetcher. Tests should inject a local, deterministic fetcher."""
    from app.crawler import fetch

    with httpx.Client(timeout=httpx.Timeout(45, connect=15), follow_redirects=True) as client:
        response = fetch(client, url)
        return response.content, response.headers.get("content-type", "application/pdf")


class AppIngestionAdapter(IngestionService):
    """Calls the existing PDF ingestion functions, then maps their stored rows."""

    def __init__(self, regulations: InMemoryRegulationRepo, *, session_factory=None,
                 fetcher: Fetcher | None = None):
        self.regulations = regulations
        self.session_factory = session_factory or SessionLocal
        self.fetcher = fetcher or http_fetcher

    def ingest_bytes(self, tenant_id: str, content: bytes, *, filename: str,
                     source_url: str | None = None, title: str | None = None) -> Regulation:
        if not content.startswith(b"%PDF-") and content[:1024].find(b"%PDF-") < 0:
            raise ValueError("Only PDF uploads are supported by the existing ingestion implementation")
        digest = hashlib.sha256(content).hexdigest()
        safe_name = PurePosixPath(filename.replace("\\", "/")).name or "regulation.pdf"
        source = source_url or f"upload://{quote(tenant_id, safe='')}/{quote(safe_name, safe='')}"
        display_title = (title or safe_name or "Uploaded regulation")[:1000]
        candidate = Candidate(source, display_title, "api_upload", source)
        process_pdf_content(candidate, content, "application/pdf")
        return self._map_stored_version(tenant_id, source, digest, display_title)

    def ingest_url(self, tenant_id: str, source_url: str) -> Regulation:
        from app.crawler import allowed_rbi_url

        if not allowed_rbi_url(source_url):
            raise ValueError("source_url must use an RBI host")
        content, content_type = self.fetcher(source_url)
        parsed = urlparse(source_url)
        title = PurePosixPath(parsed.path).name or parsed.netloc
        candidate = Candidate(source_url, title, parsed.netloc[:100] or "source_url", source_url)
        digest = hashlib.sha256(content).hexdigest()
        process_pdf_content(candidate, content, content_type)
        return self._map_stored_version(tenant_id, source_url, digest, title)

    def ingest_source_id(self, tenant_id: str, source_id: str) -> Regulation:
        if not source_id.isdigit():
            raise ValueError("source_id must be an existing numeric document ID")
        with self.session_factory() as session:
            document = session.get(Document, int(source_id))
            if document is None:
                raise LookupError("Source not found")
            version = session.scalar(
                select(DocumentVersion).where(DocumentVersion.document_id == document.id)
                .order_by(desc(DocumentVersion.fetched_at), desc(DocumentVersion.id)).limit(1)
            )
            if version is None:
                raise LookupError("Source not found")
            return self._map_stored_version(tenant_id, document.source_url, version.sha256, document.title)

    def sync_crawler_documents(self, tenant_id: str) -> None:
        """Map documents already stored by the crawler into the tenant regulation view.

        This reads existing PostgreSQL rows only; it does not download or process PDFs again.
        """
        with self.session_factory() as session:
            document_ids = session.scalars(select(Document.id).order_by(Document.id)).all()
        for document_id in document_ids:
            try:
                self.ingest_source_id(tenant_id, str(document_id))
            except LookupError:
                # A document without a stored version is not yet available to the API.
                continue

    def _map_stored_version(self, tenant_id: str, source_url: str, digest: str, title: str) -> Regulation:
        with self.session_factory() as session:
            document = session.scalar(select(Document).where(Document.source_url == source_url))
            if document is None:
                raise LookupError("Ingested document was not stored")
            version = session.scalar(select(DocumentVersion).where(
                DocumentVersion.document_id == document.id,
                DocumentVersion.sha256 == digest,
            ))
            if version is None:
                raise LookupError("Ingested version was not stored")
            chunks = session.scalars(select(TextChunk).where(
                TextChunk.version_id == version.id,
            ).order_by(TextChunk.id)).all()
            normalized_text = version.normalized_text or ""
            tenant_versions = [item for item in self.regulations.list_regulations(tenant_id)
                               if item.source_url == source_url]
            matching_hash = next((item for item in tenant_versions if item.content_hash == digest), None)
            if matching_hash:
                return matching_hash
            previous = max(tenant_versions, key=lambda item: item.version) if tenant_versions else None
            version_number = max((item.version for item in self.regulations.list_regulations(tenant_id)
                                  if item.source_url == source_url), default=0) + 1
            now = datetime.now(timezone.utc)
            regulation_id = f"rbi:{document.id}-v{version_number}"
            regulation = Regulation(
                id=regulation_id,
                title=title or document.title,
                document_type=self._document_type(document.document_type, document.source_name),
                source=document.source_name or "uploaded source",
                source_url=source_url,
                content_hash=digest,
                version=version_number,
                status=RegulationStatus.active,
                publication_date=version.publication_date,
                previous_version=previous.version if previous else None,
                created_at=now,
                updated_at=now,
            )
            if previous:
                previous.status = RegulationStatus.superseded
                previous.superseded_by = version_number
                previous.updated_at = now
                self.regulations.save_regulation(tenant_id, previous)
            self.regulations.save_regulation(tenant_id, regulation)
            for chunk in chunks:
                span = exact_span(normalized_text, chunk.content, chunk.char_start, chunk.char_end)
                if span is None:
                    # A bad or unverifiable legacy offset is omitted rather than fabricated.
                    continue
                source_span = SourceSpan(page=chunk.page_number, char_start=span[0], char_end=span[1])
                clause = RegulationClause(
                    id=str(chunk.id), regulation_id=regulation_id, text=chunk.content,
                    source_span=source_span,
                )
                for match in obligation_spans(normalized_text, chunk.content, span):
                    start, end, text = match
                    obligation = Obligation(
                        id=f"{chunk.id}:{start}", regulation_id=regulation_id,
                        clause_id=str(chunk.id), text=text,
                        source_span=SourceSpan(page=chunk.page_number, char_start=start, char_end=end),
                        metadata={"extraction": "deterministic_keyword_candidate", "requires_review": True},
                    )
                    clause.obligations.append(obligation)
                    self.regulations.save_obligation(tenant_id, obligation)
                self.regulations.save_clause(tenant_id, clause)
            return regulation

    def _previous_version(self, tenant_id: str, source_url: str) -> Regulation | None:
        versions = [item for item in self.regulations.list_regulations(tenant_id)
                    if item.source_url == source_url]
        return max(versions, key=lambda item: item.version) if versions else None

    @staticmethod
    def _document_type(document_type: str, source_name: str) -> RegulationType:
        value = f"{document_type} {source_name}".lower()
        if "faq" in value:
            return RegulationType.faq
        if "master" in value or "direction" in value:
            return RegulationType.master_direction
        return RegulationType.circular
