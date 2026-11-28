"""Interfaces the verifier needs. Implement these on top of the ingestion
agent's stores (Postgres/pgvector, graph tables). The verifier never writes
to them, it only reads."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date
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
