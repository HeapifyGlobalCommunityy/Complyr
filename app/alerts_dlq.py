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


class PostgresAlertDLQStore:
    """Durable multi-replica store for Alert Delivery & DLQ records backed by PostgreSQL + RLS."""

    def __init__(self, session_factory=None) -> None:
        if session_factory is None:
            from app.db import SessionLocal

            session_factory = SessionLocal
        self._sf = session_factory

    def save(self, tenant_id: str, rec: AlertDeliveryRecord) -> None:
        from datetime import datetime, timezone

        from sqlalchemy import select

        from app.alerts_dlq_orm import AlertDeliveryORM
        from app.db import tenant_session

        now = datetime.now(timezone.utc)
        with tenant_session(tenant_id, session_factory=self._sf) as session:
            existing = session.scalar(
                select(AlertDeliveryORM).where(
                    AlertDeliveryORM.tenant_id == tenant_id,
                    AlertDeliveryORM.alert_id == rec.alert_id,
                )
            )
            if existing is None:
                session.add(
                    AlertDeliveryORM(
                        tenant_id=tenant_id,
                        alert_id=rec.alert_id,
                        channel=rec.channel,
                        payload_json=dict(rec.payload),
                        attempts=rec.attempts,
                        max_attempts=rec.max_attempts,
                        status=rec.status,
                        last_error=rec.last_error,
                        escalated=rec.escalated,
                        history_json=list(rec.history),
                        created_at=now,
                        updated_at=now,
                    )
                )
            else:
                existing.channel = rec.channel
                existing.payload_json = dict(rec.payload)
                existing.attempts = rec.attempts
                existing.max_attempts = rec.max_attempts
                existing.status = rec.status
                existing.last_error = rec.last_error
                existing.escalated = rec.escalated
                existing.history_json = list(rec.history)
                existing.updated_at = now
            session.commit()

    def list_by_status(self, tenant_id: str, status: str | None = None) -> list[AlertDeliveryRecord]:
        from sqlalchemy import select

        from app.alerts_dlq_orm import AlertDeliveryORM
        from app.db import tenant_session

        with tenant_session(tenant_id, session_factory=self._sf) as session:
            stmt = select(AlertDeliveryORM).where(AlertDeliveryORM.tenant_id == tenant_id)
            if status is not None:
                stmt = stmt.where(AlertDeliveryORM.status == status)
            rows = session.scalars(stmt).all()
            return [
                AlertDeliveryRecord(
                    alert_id=r.alert_id,
                    channel=r.channel,
                    payload=dict(r.payload_json),
                    attempts=r.attempts,
                    max_attempts=r.max_attempts,
                    status=r.status,
                    last_error=r.last_error,
                    escalated=r.escalated,
                    history=list(r.history_json),
                )
                for r in rows
            ]


class ReliableAlertDispatcher:
    """Delivers alerts with bounded retries, exponential backoff, DLQ, and escalation."""

    def __init__(
        self,
        sender: Callable[[str, dict], None],
        *,
        max_attempts: int = 3,
        base_backoff_seconds: float = 2.0,
        escalation_handler: Callable[[AlertDeliveryRecord], None] | None = None,
        store: PostgresAlertDLQStore | None = None,
    ) -> None:
        self._sender = sender
        self.max_attempts = max(1, max_attempts)
        self.base_backoff_seconds = max(0.0, base_backoff_seconds)
        self._escalation_handler = escalation_handler
        self._store = store
        self._lock = threading.Lock()
        self.dlq: list[AlertDeliveryRecord] = []
        self.delivered: list[AlertDeliveryRecord] = []

    def dispatch(
        self,
        alert_id: str,
        channel: str,
        payload: dict,
        *,
        tenant_id: str = "default",
        now: float | None = None,
    ) -> AlertDeliveryRecord:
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
                if self._store is not None:
                    self._store.save(tenant_id, rec)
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
        if self._store is not None:
            self._store.save(tenant_id, rec)
        return rec
