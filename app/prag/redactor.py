"""Deterministic PII redaction for Indian NBFC compliance text (Regex + optional Presidio NER).

Replaces raw sensitive identifiers (and, when enabled, free-text names/addresses
via Microsoft Presidio) with stable HMAC-pseudonymized tokens such as
``[REDACTED:PAN:a1b2c3d4]`` so downstream reasoning keeps entity coreference
without exposing raw personal data to LLMs, caches, or audit logs.

Security invariant: NO hardcoded default HMAC secret key exists. Callers must
provide ``secret_key`` explicitly or configure ``PRAG_REDACTION_SECRET`` in the
environment; startup fails closed if it is missing.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import unicodedata
from dataclasses import dataclass, field

# Invisible / zero-width / bidi format characters used to obfuscate IDs (e.g. Aadhaar).
_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")

from .ner import NERBackend, filter_and_sort_spans

logger = logging.getLogger(__name__)

# Verhoeff checksum tables (used by UIDAI for 12-digit Aadhaar numbers).
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def is_valid_verhoeff(digits: str) -> bool:
    """Return True iff ``digits`` is a non-empty decimal string passing Verhoeff checksum."""
    if not digits or not digits.isdigit():
        return False
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def get_redaction_secret() -> str:
    """Load required ``PRAG_REDACTION_SECRET`` from env; fail closed if absent."""
    secret = os.getenv("PRAG_REDACTION_SECRET", "").strip()
    if not secret:
        raise RuntimeError(
            "PRAG_REDACTION_SECRET environment variable must be set to a strong non-empty secret."
        )
    return secret


# Context keywords immediately preceding a 12-digit string that indicate a sensitive account/ID.
_SENSITIVE_12DIGIT_CONTEXT = re.compile(
    r"(?i)(?:account|acct|a/c|loan|cust(?:omer)?|folio|card|client|ref(?:erence)?|id|number|no\.?)\s*(?:is|:|#)?\s*$"
)

# Candidate 12-digit Aadhaar pattern: plain, space, hyphen, or dot separated.
_AADHAAR_CANDIDATE_RE = re.compile(r"\b[2-9][0-9]{3}[\s\-.]?[0-9]{4}[\s\-.]?[0-9]{4}\b")

# Indian phone numbers including oddly grouped variants:
# e.g. +91 9876543210, +91-987-654-3210, 987 654 3210, 9876-543-210, (0)98765 43210, +91 98 76 54 32 10
_PHONE_CANDIDATE_RE = re.compile(
    r"(?<!\w)(?:\+91[\s\-.]?|\(?0\)?[\s\-.]?)?[6-9](?:[\s\-.]?[0-9]){9}(?!\w)"
)

# Ordered from most specific to least specific to prevent partial overlaps.
_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("PAN", re.compile(r"(?i)\b[A-Z]{5}[0-9]{4}[A-Z]\b")),
    ("IFSC", re.compile(r"(?i)\b[A-Z]{4}0[A-Z0-9]{6}\b")),
    (
        "DOB",
        re.compile(
            r"(?i)(\b(?:d\.?o\.?b\.?|date\s+of\s+birth|birth\s*date|born(?:\s+on)?)\s*(?:is|:|-)?\s*)"
            r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{4})\b"
        ),
    ),
    (
        "BANK_ACCOUNT",
        re.compile(
            r"(?i)(\b(?:account|acct|a/c)\s{0,3}(?:no\.?|number|#)?\s{0,3}(?:is|:|-)?\s{0,3})"
            r"([0-9][0-9\-\s\.]{7,20}[0-9])\b"
        ),
    ),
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
    """Stateless, deterministic redactor combining Indian regexes + Verhoeff + optional Presidio NER."""

    def __init__(
        self,
        secret_key: str,
        *,
        ner_backend: NERBackend | None = None,
        ner_min_score: float = 0.55,
    ):
        if not secret_key or not secret_key.strip():
            raise ValueError("secret_key must be a non-empty string (set PRAG_REDACTION_SECRET)")
        self._key = secret_key.encode("utf-8")
        self._ner_backend = ner_backend
        self._ner_min_score = ner_min_score

    @classmethod
    def from_env(
        cls,
        *,
        ner_backend: NERBackend | None = None,
        ner_min_score: float | None = None,
    ) -> "PIIRedactor":
        """Construct a ``PIIRedactor`` using ``PRAG_REDACTION_SECRET`` from the environment."""
        min_score = (
            ner_min_score
            if ner_min_score is not None
            else float(os.getenv("PRAG_NER_MIN_SCORE", "0.55"))
        )
        if ner_backend is None:
            logger.warning(
                "PIIRedactor initialized in regex-only mode (NER disabled); "
                "free-text person names, street addresses, and Devanagari PII are not redacted."
            )
        return cls(get_redaction_secret(), ner_backend=ner_backend, ner_min_score=min_score)

    def _token(self, category: str, raw_value: str) -> str:
        normalized = re.sub(r"[\s\-.]+", "", raw_value.strip().upper()).encode("utf-8")
        digest = hmac.new(self._key, f"{category}:".encode("utf-8") + normalized, hashlib.sha256).hexdigest()[:8]
        return f"[REDACTED:{category}:{digest}]"

    def redact(self, text: str) -> RedactionResult:
        """Redact structured PII (regex + Verhoeff) and optional unstructured PII (NER) from ``text``."""
        if not text:
            return RedactionResult(
                redacted_text=text or "",
                counts={},
                ner_enabled=self._ner_backend is not None,
                ner_backend=self._ner_backend.name if self._ner_backend else None,
            )

        counts: dict[str, int] = {}
        # Normalize Unicode confusables and strip zero-width/bidi chars before PII matching.
        current = _INVISIBLE_CHARS_RE.sub("", unicodedata.normalize("NFKC", text))

        # 1. Deterministic regex pass for EMAIL, PAN, IFSC, BANK_ACCOUNT, UPI
        for category, pattern in _PII_PATTERNS:
            def _replace(match: re.Match[str], cat: str = category) -> str:
                counts[cat] = counts.get(cat, 0) + 1
                if match.lastindex and match.lastindex >= 2:
                    return match.group(1) + self._token(cat, match.group(2))
                return self._token(cat, match.group(0))

            current = pattern.sub(_replace, current)

        # 2. 12-digit Aadhaar pass with Verhoeff checksum + sensitive-context fallback
        def _replace_aadhaar(match: re.Match[str]) -> str:
            raw = match.group(0)
            digits = re.sub(r"[\s\-.]+", "", raw)
            if len(digits) == 12 and is_valid_verhoeff(digits):
                counts["AADHAAR"] = counts.get("AADHAAR", 0) + 1
                return self._token("AADHAAR", digits)
            # Fail safe: if a rejected 12-digit string sits in sensitive account/ID context, still redact it.
            prefix = match.string[max(0, match.start() - 32) : match.start()]
            if _SENSITIVE_12DIGIT_CONTEXT.search(prefix):
                counts["ACCOUNT_ID"] = counts.get("ACCOUNT_ID", 0) + 1
                return self._token("ACCOUNT_ID", digits)
            return raw

        current = _AADHAAR_CANDIDATE_RE.sub(_replace_aadhaar, current)

        # 3. Indian phone pass (supports plain, spaced, hyphenated, dotted, and oddly grouped formats)
        def _replace_phone(match: re.Match[str]) -> str:
            raw = match.group(0)
            digits = re.sub(r"\D+", "", raw)
            if digits.startswith("91") and len(digits) == 12:
                local = digits[2:]
            elif digits.startswith("0") and len(digits) == 11:
                local = digits[1:]
            else:
                local = digits
            if len(local) != 10 or local[0] not in "6789":
                return raw
            counts["PHONE"] = counts.get("PHONE", 0) + 1
            return self._token("PHONE", local)

        current = _PHONE_CANDIDATE_RE.sub(_replace_phone, current)

        # 4. Optional NER pass for free-text PERSON / LOCATION (addresses)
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
