"""Alert retry with exponential backoff, Dead-Letter Queue (DLQ), and escalation."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class AlertDeliveryRecord:
    alert_id: str
    channel: str
    payload: dict
    attempts: int = 0
    max_attempts: int = 3
    status: str = "PENDING"  # PENDING | DELIVERED | DLQ
    last_error: str | None = None
    next_retry_at: float = 0.0
    escalated: bool = False
    history: list[str] = field(default_factory=list)


class ReliableAlertDispatcher:
    """Delivers alerts with bounded retries, exponential backoff, DLQ, and escalation."""

    def __init__(
        self,
        sender: Callable[[str, dict], None],
        *,
        max_attempts: int = 3,
        base_backoff_seconds: float = 2.0,
        escalation_handler: Callable[[AlertDeliveryRecord], None] | None = None,
    ) -> None:
        self._sender = sender
        self.max_attempts = max(1, max_attempts)
        self.base_backoff_seconds = max(0.0, base_backoff_seconds)
        self._escalation_handler = escalation_handler
        self._lock = threading.Lock()
        self.dlq: list[AlertDeliveryRecord] = []
        self.delivered: list[AlertDeliveryRecord] = []

    def dispatch(self, alert_id: str, channel: str, payload: dict, *, now: float | None = None) -> AlertDeliveryRecord:
        ts = time.time() if now is None else now
        rec = AlertDeliveryRecord(
            alert_id=alert_id,
            channel=channel,
            payload=payload,
            max_attempts=self.max_attempts,
        )
        while rec.attempts < rec.max_attempts:
            rec.attempts += 1
            try:
                self._sender(channel, payload)
                rec.status = "DELIVERED"
                rec.history.append(f"attempt_{rec.attempts}:ok")
                with self._lock:
                    self.delivered.append(rec)
                return rec
            except Exception as exc:
                rec.last_error = str(exc)
                rec.history.append(f"attempt_{rec.attempts}:err:{exc}")
                backoff = self.base_backoff_seconds * (2 ** (rec.attempts - 1))
                rec.next_retry_at = ts + backoff

        rec.status = "DLQ"
        with self._lock:
            self.dlq.append(rec)
        if self._escalation_handler is not None:
            self._escalation_handler(rec)
            rec.escalated = True
        return rec
