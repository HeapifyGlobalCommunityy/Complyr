"""Interfaces and PostgreSQL/LLM adapters for the Verifier Agent.

Protocols can be satisfied by in-memory fakes (tests/demo) or by the
PostgreSQL-backed adapters (`PostgresCorpusRepo`, `PostgresTenantGraphRepo`,
`PostgresVerificationStore`) and `NemotronLLMClient` below.
"""
from __future__ import annotations
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Awaitable, Callable, Protocol


@dataclass
class Document:
    id: str
    status: str                       # active | superseded | withdrawn
    effective_date: date | None = None
    superseded_by: str | None = None


@dataclass
class Clause:
    id: str
    document_id: str
    text: str
    page: int | None = None
    # e.g. {"layers": ["Middle", "Upper"], "products": ["gold_loan"], "requires_outsourcing": True}
    applicability: dict[str, Any] = field(default_factory=dict)


class CorpusRepo(Protocol):
    async def get_document(self, document_id: str) -> Document | None: ...
    async def get_clause(self, document_id: str, clause_id: str) -> Clause | None: ...


class TenantGraphRepo(Protocol):
    async def entity_exists(self, tenant_id: str, entity_type: str, entity_id: str) -> bool: ...


class LLMClient(Protocol):
    """Use a DIFFERENT model from the generator. Must return parsed JSON."""
    model_name: str
    async def complete_json(self, system: str, user: str) -> dict: ...


class VerificationStore(Protocol):
    async def save(self, tenant_id: str, request: Any, result: Any) -> str: ...
    async def get(self, tenant_id: str, verification_id: str) -> Any | None: ...


AuditHook = Callable[[str, str, dict], Awaitable[None]]   # (tenant_id, event, payload)


# ------------------------------------------------------------------------------
# PostgreSQL & OpenAI-Compatible Adapters
# ------------------------------------------------------------------------------

def _parse_int_id(raw_id: str) -> int | None:
    """Extract numeric ID from '12', 'doc:12', 'rbi:12', etc."""
    if raw_id.isdigit():
        return int(raw_id)
    match = re.search(r"(\d+)$", raw_id.strip())
    return int(match.group(1)) if match else None


class PostgresCorpusRepo:
    """Read-only CorpusRepo backed by ingestion's documents, document_versions, and text_chunks."""

    def __init__(self, session_factory=None):
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        self._session_factory = session_factory

    async def get_document(self, document_id: str) -> Document | None:
        from sqlalchemy import desc, select
        from app.models import Document as ORMDocument, DocumentVersion

        doc_pk = _parse_int_id(document_id)
        if doc_pk is None:
            return None

        with self._session_factory() as session:
            doc = session.get(ORMDocument, doc_pk)
            if doc is None:
                return None
            latest = session.scalar(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == doc.id)
                .order_by(desc(DocumentVersion.fetched_at), desc(DocumentVersion.id))
                .limit(1)
            )
            return Document(
                id=str(doc.id),
                status="active",
                effective_date=latest.publication_date if latest else None,
            )

    async def get_clause(self, document_id: str, clause_id: str) -> Clause | None:
        from sqlalchemy import desc, select
        from app.models import DocumentVersion, TextChunk

        doc_pk = _parse_int_id(document_id)
        if doc_pk is None:
            return None

        with self._session_factory() as session:
            latest_ver_id = session.scalar(
                select(DocumentVersion.id)
                .where(DocumentVersion.document_id == doc_pk)
                .order_by(desc(DocumentVersion.fetched_at), desc(DocumentVersion.id))
                .limit(1)
            )
            if latest_ver_id is None:
                return None

            chunk = None
            if clause_id.isdigit():
                chunk = session.scalar(
                    select(TextChunk).where(
                        TextChunk.version_id == latest_ver_id,
                        TextChunk.id == int(clause_id),
                    )
                )
            if chunk is None:
                chunk = session.scalar(
                    select(TextChunk)
                    .where(
                        TextChunk.version_id == latest_ver_id,
                        TextChunk.section_heading.ilike(f"%{clause_id}%"),
                    )
                    .limit(1)
                )
            if chunk is None:
                chunk = session.scalar(
                    select(TextChunk)
                    .where(
                        TextChunk.version_id == latest_ver_id,
                        TextChunk.content.ilike(f"%{clause_id}%"),
                    )
                    .limit(1)
                )
            if chunk is None:
                return None

            return Clause(
                id=str(chunk.id),
                document_id=str(doc_pk),
                text=chunk.content,
                page=chunk.page_number,
            )


class PostgresTenantGraphRepo:
    """Read-only TenantGraphRepo backed by the tenant_entities PostgreSQL table."""

    def __init__(self, session_factory=None):
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        self._session_factory = session_factory

    async def entity_exists(self, tenant_id: str, entity_type: str, entity_id: str) -> bool:
        from sqlalchemy import select
        from app.models import TenantEntity

        with self._session_factory() as session:
            row = session.scalar(
                select(TenantEntity.id).where(
                    TenantEntity.tenant_id == tenant_id,
                    TenantEntity.entity_type == entity_type,
                    TenantEntity.entity_id == entity_id,
                )
            )
            return row is not None


class PostgresVerificationStore:
    """Persists VerificationResult records in PostgreSQL for auditability."""

    def __init__(self, session_factory=None):
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        self._session_factory = session_factory

    async def save(self, tenant_id: str, request: Any, result: Any) -> str:
        from app.models import VerificationRecord

        ver_id = getattr(result, "id", None) or f"VER-{uuid.uuid4().hex[:12].upper()}"
        req_dict = request.model_dump(mode="json") if hasattr(request, "model_dump") else dict(request)
        res_dict = result.model_dump(mode="json") if hasattr(result, "model_dump") else dict(result)
        res_dict["id"] = ver_id

        with self._session_factory() as session:
            rec = VerificationRecord(
                id=ver_id,
                tenant_id=tenant_id,
                output_type=req_dict.get("output_type", "check"),
                verdict=res_dict.get("verdict", "needs_human"),
                action=res_dict.get("action", "escalate"),
                confidence=float(res_dict.get("confidence", 0.0)),
                citation_coverage=float(res_dict.get("citation_coverage", 0.0)),
                human_review_required=bool(res_dict.get("human_review_required", False)),
                sha256=res_dict.get("sha256"),
                request_json=req_dict,
                result_json=res_dict,
                created_at=datetime.now(timezone.utc),
            )
            session.add(rec)
            session.commit()
        return ver_id

    async def get(self, tenant_id: str, verification_id: str) -> Any | None:
        from sqlalchemy import select
        from app.models import VerificationRecord

        with self._session_factory() as session:
            rec = session.scalar(
                select(VerificationRecord).where(
                    VerificationRecord.id == verification_id,
                    VerificationRecord.tenant_id == tenant_id,
                )
            )
            if rec is None:
                return None
            return rec.result_json


class NemotronLLMClient:
    """Real LLMClient adapter using an OpenAI-compatible endpoint (NVIDIA Nemotron / OpenAI)."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model_name: str | None = None,
        *,
        generator_model: str | None = None,
        enforce_separation: bool = True,
    ):
        from app.config import settings

        self.api_key = api_key if api_key is not None else settings.verifier_api_key
        self.base_url = base_url if base_url is not None else settings.verifier_base_url
        self.model_name = model_name if model_name is not None else settings.verifier_model
        gen_model = generator_model if generator_model is not None else settings.nemotron_model
        if enforce_separation and self.model_name and gen_model and self.model_name.strip() == gen_model.strip():
            raise ValueError(
                f"VERIFIER_MODEL ('{self.model_name}') must differ from generator NEMOTRON_MODEL ('{gen_model}')"
            )

    async def complete_json(self, system: str, user: str) -> dict:
        if not self.api_key or self.api_key == "your_nvidia_api_key_here":
            raise RuntimeError("NVIDIA_API_KEY is not configured for NemotronLLMClient")

        import time
        from app.llm_runtime import (
            DEFAULT_LLM_TIMEOUT_SECONDS,
            extract_token_usage,
            get_shared_async_openai_client,
            log_llm_call,
            retry_async,
        )

        client = get_shared_async_openai_client(
            self.api_key,
            self.base_url,
            timeout=DEFAULT_LLM_TIMEOUT_SECONDS,
        )
        t0 = time.perf_counter()

        async def _call():
            return await client.chat.completions.create(
                model=self.model_name,
                temperature=0.0,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )

        try:
            response, attempts = await retry_async(_call)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            log_llm_call(
                component="verifier",
                model=self.model_name,
                prompt_version="verifier-v1",
                latency_ms=latency_ms,
                usage=extract_token_usage(response),
                attempts=attempts,
                status="ok",
            )
        except Exception:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            log_llm_call(
                component="verifier",
                model=self.model_name,
                prompt_version="verifier-v1",
                latency_ms=latency_ms,
                status="error",
            )
            raise

        raw = (response.choices[0].message.content or "").strip()
        # Strip markdown fences if present
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
        return json.loads(raw)
