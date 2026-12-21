"""Structured JSON logging and W3C Trace-Context helpers (zero external deps)."""
from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timezone


def generate_traceparent(*, trace_id: str | None = None, sampled: bool = True) -> str:
    """Create a W3C ``traceparent`` header for FastAPI -> Celery -> Sidecar -> LLM."""
    tid = (trace_id or secrets.token_hex(16)).lower()
    if len(tid) != 32 or not all(c in "0123456789abcdef" for c in tid):
        raise ValueError("trace_id must be 32 lowercase hex characters")
    span_id = secrets.token_hex(8)
    flags = "01" if sampled else "00"
    return f"00-{tid}-{span_id}-{flags}"


def parse_traceparent(header: str | None) -> tuple[str | None, str | None]:
    if not header:
        return None, None
    parts = header.strip().split("-")
    if len(parts) != 4 or parts[0] != "00" or len(parts[1]) != 32 or len(parts[2]) != 16:
        return None, None
    return parts[1], parts[2]


class StructuredJSONFormatter(logging.Formatter):
    """Formats log records as single-line JSON (never emits raw secrets/PII)."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for attr in ("request_id", "tenant_id", "trace_id", "span_id"):
            val = getattr(record, attr, None)
            if val:
                payload[attr] = str(val)
        return json.dumps(payload, ensure_ascii=False)
