from __future__ import annotations

from abc import ABC, abstractmethod

from regulatory.models import Regulation


class IngestionService(ABC):
    """Operations the regulation API needs from an ingestion implementation."""

    @abstractmethod
    def ingest_bytes(self, tenant_id: str, content: bytes, *, filename: str,
                     source_url: str | None = None, title: str | None = None) -> Regulation:
        raise NotImplementedError

    @abstractmethod
    def ingest_url(self, tenant_id: str, source_url: str) -> Regulation:
        raise NotImplementedError

    @abstractmethod
    def ingest_source_id(self, tenant_id: str, source_id: str) -> Regulation:
        raise NotImplementedError
