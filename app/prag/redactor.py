"""Deterministic PII redaction for Indian NBFC compliance text (Regex + optional Presidio NER).

Replaces raw sensitive identifiers (and, when enabled, free-text names/addresses
via Microsoft Presidio) with stable HMAC-pseudonymized tokens such as
``[REDACTED:PAN:a1b2c3d4]`` so downstream reasoning keeps entity coreference
without exposing raw personal data to LLMs, caches, or audit logs.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from dataclasses import dataclass, field

from .ner import NERBackend, filter_and_sort_spans

logger = logging.getLogger(__name__)

# Ordered from most specific to least specific to prevent partial overlaps.
_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("PAN", re.compile(r"(?i)\b[A-Z]{5}[0-9]{4}[A-Z]\b")),
    ("IFSC", re.compile(r"(?i)\b[A-Z]{4}0[A-Z0-9]{6}\b")),
    (
        "BANK_ACCOUNT",
        re.compile(
            r"(?i)(\b(?:account|acct|a/c)\s{0,3}(?:no\.?|number|#|:)?\s{0,3})"
            r"([0-9][0-9\-\s]{7,18}[0-9])\b"
        ),
    ),
    ("AADHAAR", re.compile(r"\b[2-9][0-9]{3}[\s\-]?[0-9]{4}[\s\-]?[0-9]{4}\b")),
    ("PHONE", re.compile(r"(?<!\w)(?:\+91[\s\-]?|0)?[6-9][0-9]{4}[\s\-]?[0-9]{5}(?!\w)")),
    ("UPI", re.compile(r"\b[a-zA-Z0-9.\-_]{2,64}@[a-zA-Z]{2,32}\b")),
)


@dataclass(frozen=True)
class RedactionResult:
    """Output of PII redaction — intentionally contains NO raw PII values."""
    redacted_text: str
    counts: dict[str, int] = field(default_factory=dict)
    ner_enabled: bool = False
    ner_backend: str | None = None

    @property
    def total_redacted(self) -> int:
        return sum(self.counts.values())

    @property
    def had_pii(self) -> bool:
        return self.total_redacted > 0


class PIIRedactor:
    """Stateless, deterministic redactor combining Indian regexes + optional Presidio NER."""

    def __init__(
        self,
        secret_key: str = "complyr-prag-default-key",
        *,
        ner_backend: NERBackend | None = None,
        ner_min_score: float = 0.55,
    ):
        if not secret_key:
            raise ValueError("secret_key must be non-empty")
        self._key = secret_key.encode("utf-8")
        self._ner_backend = ner_backend
        self._ner_min_score = ner_min_score

    def _token(self, category: str, raw_value: str) -> str:
        normalized = re.sub(r"[\s\-]+", "", raw_value.strip().upper()).encode("utf-8")
        digest = hmac.new(self._key, f"{category}:".encode("utf-8") + normalized, hashlib.sha256).hexdigest()[:8]
        return f"[REDACTED:{category}:{digest}]"

    def redact(self, text: str) -> RedactionResult:
        """Redact structured PII (regex) and optional unstructured PII (NER) from ``text``."""
        if not text:
            return RedactionResult(
                redacted_text=text or "",
                counts={},
                ner_enabled=self._ner_backend is not None,
                ner_backend=self._ner_backend.name if self._ner_backend else None,
            )

        counts: dict[str, int] = {}
        current = text

        # 1. Deterministic regex pass for structured Indian identifiers
        for category, pattern in _PII_PATTERNS:
            def _replace(match: re.Match[str], cat: str = category) -> str:
                counts[cat] = counts.get(cat, 0) + 1
                if match.lastindex and match.lastindex >= 2:
                    return match.group(1) + self._token(cat, match.group(2))
                return self._token(cat, match.group(0))

            current = pattern.sub(_replace, current)

        # 2. Optional NER pass for free-text PERSON / LOCATION (addresses)
        ner_used = False
        ner_name: str | None = None
        if self._ner_backend is not None:
            ner_name = self._ner_backend.name
            try:
                raw_spans = self._ner_backend.detect(current, min_score=self._ner_min_score)
                safe_spans = filter_and_sort_spans(current, raw_spans, min_score=self._ner_min_score)
                for span in safe_spans:
                    raw_fragment = current[span.start : span.end]
                    token = self._token(span.entity_type, raw_fragment)
                    current = current[: span.start] + token + current[span.end :]
                    counts[span.entity_type] = counts.get(span.entity_type, 0) + 1
                ner_used = True
            except Exception as exc:
                logger.warning("NER redaction failed (%s); regex redactions preserved: %s", ner_name, exc)

        return RedactionResult(
            redacted_text=current,
            counts=counts,
            ner_enabled=ner_used,
            ner_backend=ner_name,
        )
