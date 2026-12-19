"""Pluggable NER backend for free-text PII redaction (Microsoft Presidio + allowlist).

Design notes:
- Regulatory documents and compliance policies mention statutory bodies and
  jurisdictions ("Reserve Bank of India", "NBFC", "India", "Mumbai"). The
  ``LEGAL_ALLOWLIST`` prevents NER from corrupting those authoritative terms.
- ``PresidioNERBackend`` lazily imports ``presidio_analyzer`` so core services
  and unit tests stay lightweight when NER dependencies are not installed.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger(__name__)

# Terms that must never be masked by NER inside Indian regulatory text.
LEGAL_ALLOWLIST: frozenset[str] = frozenset({
    "rbi",
    "reserve bank of india",
    "sebi",
    "mca",
    "fiu-ind",
    "fatf",
    "pmla",
    "dpdp",
    "dpdp act",
    "nbfc",
    "nbfcs",
    "hfc",
    "lsp",
    "dla",
    "kyc",
    "v-cip",
    "vcip",
    "aml",
    "cic",
    "kfs",
    "india",
    "government of india",
    "mumbai",
    "new delhi",
    "delhi",
    "chennai",
    "kolkata",
    "bengaluru",
    "hyderabad",
    "pune",
})

# Default free-text entity types handled by NER (structured IDs are handled by regex).
DEFAULT_NER_ENTITIES: tuple[str, ...] = ("PERSON", "LOCATION")


@dataclass(frozen=True)
class NERSpan:
    entity_type: str
    start: int
    end: int
    score: float


class NERBackend(Protocol):
    """Protocol implemented by ``PresidioNERBackend`` and lightweight test doubles."""
    name: str
    def detect(self, text: str, *, min_score: float = 0.55) -> list[NERSpan]: ...


class PresidioNERBackend:
    """Microsoft Presidio AnalyzerEngine wrapper with lazy initialization."""

    name = "presidio"

    def __init__(
        self,
        *,
        entities: tuple[str, ...] = DEFAULT_NER_ENTITIES,
        language: str = "en",
        analyzer=None,
    ):
        self._entities = list(entities)
        self._language = language
        self._analyzer = analyzer

    def _ensure_analyzer(self):
        if self._analyzer is None:
            from presidio_analyzer import AnalyzerEngine

            self._analyzer = AnalyzerEngine()
        return self._analyzer

    def detect(self, text: str, *, min_score: float = 0.55) -> list[NERSpan]:
        if not text:
            return []
        analyzer = self._ensure_analyzer()
        results = analyzer.analyze(
            text=text,
            entities=self._entities,
            language=self._language,
            score_threshold=min_score,
        )
        spans: list[NERSpan] = []
        for res in results:
            fragment = text[res.start : res.end].strip().lower()
            if not fragment or fragment in LEGAL_ALLOWLIST:
                continue
            spans.append(
                NERSpan(
                    entity_type=res.entity_type,
                    start=res.start,
                    end=res.end,
                    score=float(res.score),
                )
            )
        return spans


def filter_and_sort_spans(text: str, spans: list[NERSpan], *, min_score: float = 0.55) -> list[NERSpan]:
    """Filter low-confidence/allowlisted/out-of-bounds spans and return non-overlapping spans."""
    valid: list[NERSpan] = []
    text_len = len(text)
    for span in spans:
        if span.score < min_score:
            continue
        if span.start < 0 or span.end > text_len or span.end <= span.start:
            continue
        fragment = text[span.start : span.end].strip()
        # Never mask already-redacted placeholders or statutory terms
        if fragment.startswith("[REDACTED:") or fragment.lower() in LEGAL_ALLOWLIST:
            continue
        valid.append(span)

    # Sort highest score first (longest tie-break) to resolve overlaps deterministically
    valid.sort(key=lambda s: (s.start, -(s.end - s.start), -s.score))
    non_overlapping: list[NERSpan] = []
    last_end = -1
    for span in valid:
        if span.start >= last_end:
            non_overlapping.append(span)
            last_end = span.end
    # Return reverse order so string slicing preserves earlier offsets
    non_overlapping.reverse()
    return non_overlapping


def build_default_ner_backend() -> NERBackend | None:
    """Return ``PresidioNERBackend`` only when ``PRAG_NER_ENABLED=true`` and Presidio is importable."""
    import os

    if os.getenv("PRAG_NER_ENABLED", "false").strip().lower() != "true":
        return None
    try:
        import presidio_analyzer  # noqa: F401

        return PresidioNERBackend()
    except ImportError:
        logger.warning(
            "PRAG_NER_ENABLED=true but presidio-analyzer is not installed; "
            "falling back to regex-only redaction. Install requirements-ner.txt."
        )
        return None
