"""PostgreSQL/SQLAlchemy implementations of the regulatory & compliance repository protocols.

Drop-in replacements for ``InMemory*Repo`` classes in ``regulatory.repositories``.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select, text


def _bind_rls(session, tenant_id: str) -> None:
    """Bind PostgreSQL RLS ``app.tenant_id`` locally for this transaction (no-op on SQLite)."""
    tid = (tenant_id or "").strip()
    if not tid:
        raise ValueError("tenant_id must be a non-empty string for RLS context")
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        session.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": tid})

from regulatory.models import AuditEvent, IngestionJob, Obligation, Regulation, RegulationClause
from regulatory.orm_models import (
    RegAssessmentRecord,
    RegAuditEventRecord,
    RegClauseRecord,
    RegIngestionJobRecord,
    RegObligationRecord,
    RegRegulationRecord,
    RegTenantProfileRecord,
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _get_session_factory(session_factory=None):
    if session_factory is not None:
        return session_factory
    from app.db import SessionLocal
    return SessionLocal


class PostgresRegulationRepo:
    """Tenant-scoped SQLAlchemy repository mirroring ``InMemoryRegulationRepo``."""

    def __init__(self, session_factory=None):
        self._sf = _get_session_factory(session_factory)

    def save_regulation(self, tenant_id: str, regulation: Regulation) -> None:
        data = regulation.model_dump(mode="json")
        with self._sf() as session:
            existing = session.get(RegRegulationRecord, (tenant_id, regulation.id))
            if existing is None:
                session.add(
                    RegRegulationRecord(
                        tenant_id=tenant_id,
                        regulation_id=regulation.id,
                        payload_json=data,
                        updated_at=_now_utc(),
                    )
                )
            else:
                existing.payload_json = data
                existing.updated_at = _now_utc()
            session.commit()

    def get_regulation(self, tenant_id: str, regulation_id: str) -> Regulation | None:
        with self._sf() as session:
            row = session.get(RegRegulationRecord, (tenant_id, regulation_id))
            return Regulation.model_validate(row.payload_json) if row else None

    def list_regulations(self, tenant_id: str) -> list[Regulation]:
        with self._sf() as session:
            rows = session.scalars(
                select(RegRegulationRecord).where(RegRegulationRecord.tenant_id == tenant_id)
            ).all()
            return [Regulation.model_validate(r.payload_json) for r in rows]

    def save_clause(self, tenant_id: str, clause: RegulationClause) -> None:
        data = clause.model_dump(mode="json")
        with self._sf() as session:
            existing = session.get(RegClauseRecord, (tenant_id, clause.regulation_id, clause.id))
            if existing is None:
                session.add(
                    RegClauseRecord(
                        tenant_id=tenant_id,
                        regulation_id=clause.regulation_id,
                        clause_id=clause.id,
                        payload_json=data,
                        updated_at=_now_utc(),
                    )
                )
            else:
                existing.payload_json = data
                existing.updated_at = _now_utc()
            session.commit()

    def list_clauses(self, tenant_id: str, regulation_id: str) -> list[RegulationClause] | None:
        with self._sf() as session:
            if session.get(RegRegulationRecord, (tenant_id, regulation_id)) is None:
                return None
            rows = session.scalars(
                select(RegClauseRecord).where(
                    RegClauseRecord.tenant_id == tenant_id,
                    RegClauseRecord.regulation_id == regulation_id,
                )
            ).all()
            return [RegulationClause.model_validate(r.payload_json) for r in rows]

    def save_obligation(self, tenant_id: str, obligation: Obligation) -> None:
        data = obligation.model_dump(mode="json")
        with self._sf() as session:
            existing = session.get(RegObligationRecord, (tenant_id, obligation.regulation_id, obligation.id))
            if existing is None:
                session.add(
                    RegObligationRecord(
                        tenant_id=tenant_id,
                        regulation_id=obligation.regulation_id,
                        obligation_id=obligation.id,
                        payload_json=data,
                        updated_at=_now_utc(),
                    )
                )
            else:
                existing.payload_json = data
                existing.updated_at = _now_utc()
            session.commit()

    def list_obligations(self, tenant_id: str, regulation_id: str) -> list[Obligation]:
        with self._sf() as session:
            rows = session.scalars(
                select(RegObligationRecord).where(
                    RegObligationRecord.tenant_id == tenant_id,
                    RegObligationRecord.regulation_id == regulation_id,
                )
            ).all()
            return [Obligation.model_validate(r.payload_json) for r in rows]

    def list_all_obligations(self, tenant_id: str) -> list[Obligation]:
        with self._sf() as session:
            rows = session.scalars(
                select(RegObligationRecord).where(RegObligationRecord.tenant_id == tenant_id)
            ).all()
            return [Obligation.model_validate(r.payload_json) for r in rows]


class PostgresJobRepo:
    """Tenant-scoped SQLAlchemy repository mirroring ``InMemoryJobRepo``."""

    def __init__(self, session_factory=None):
        self._sf = _get_session_factory(session_factory)

    def save_job(self, job: IngestionJob) -> None:
        data = job.model_dump(mode="json")
        with self._sf() as session:
            existing = session.get(RegIngestionJobRecord, job.job_id)
            if existing is None:
                session.add(
                    RegIngestionJobRecord(
                        job_id=job.job_id,
                        tenant_id=job.tenant_id,
                        idempotency_key=job.idempotency_key,
                        payload_json=data,
                        updated_at=_now_utc(),
                    )
                )
            else:
                existing.payload_json = data
                existing.idempotency_key = job.idempotency_key
                existing.updated_at = _now_utc()
            session.commit()

    def get_job(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        with self._sf() as session:
            row = session.get(RegIngestionJobRecord, job_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            return IngestionJob.model_validate(row.payload_json)

    def get_by_idempotency_key(self, tenant_id: str, key: str) -> IngestionJob | None:
        with self._sf() as session:
            row = session.scalar(
                select(RegIngestionJobRecord).where(
                    RegIngestionJobRecord.tenant_id == tenant_id,
                    RegIngestionJobRecord.idempotency_key == key,
                )
            )
            return IngestionJob.model_validate(row.payload_json) if row else None

    def list_jobs(self, tenant_id: str) -> list[IngestionJob]:
        with self._sf() as session:
            rows = session.scalars(
                select(RegIngestionJobRecord).where(RegIngestionJobRecord.tenant_id == tenant_id)
            ).all()
            return [IngestionJob.model_validate(r.payload_json) for r in rows]


class PostgresAuditRepo:
    """Append-only SQLAlchemy repository mirroring ``InMemoryAuditRepo``."""

    def __init__(self, session_factory=None):
        self._sf = _get_session_factory(session_factory)

    def append(self, event: AuditEvent) -> None:
        data = event.model_dump(mode="json")
        with self._sf() as session:
            session.add(
                RegAuditEventRecord(
                    tenant_id=event.tenant_id,
                    event_id=getattr(event, "event_id", None),
                    payload_json=data,
                    created_at=_now_utc(),
                )
            )
            session.commit()

    def list_events(self, tenant_id: str) -> list[AuditEvent]:
        with self._sf() as session:
            rows = session.scalars(
                select(RegAuditEventRecord)
                .where(RegAuditEventRecord.tenant_id == tenant_id)
                .order_by(RegAuditEventRecord.id.asc())
            ).all()
            return [AuditEvent.model_validate(r.payload_json) for r in rows]


class PostgresProfileRepo:
    """Tenant-scoped SQLAlchemy repository mirroring ``InMemoryProfileRepo``."""

    def __init__(self, session_factory=None):
        self._sf = _get_session_factory(session_factory)

    def set_profile(self, tenant_id: str, profile: dict) -> None:
        with self._sf() as session:
            _bind_rls(session, tenant_id)
            existing = session.get(RegTenantProfileRecord, tenant_id)
            if existing is None:
                session.add(
                    RegTenantProfileRecord(
                        tenant_id=tenant_id,
                        profile_json=dict(profile),
                        updated_at=_now_utc(),
                    )
                )
            else:
                existing.profile_json = dict(profile)
                existing.updated_at = _now_utc()
            session.commit()

    def get_profile(self, tenant_id: str) -> dict | None:
        with self._sf() as session:
            _bind_rls(session, tenant_id)
            row = session.get(RegTenantProfileRecord, tenant_id)
            return dict(row.profile_json) if row else None


class PostgresAssessmentRepo:
    """Tenant-scoped SQLAlchemy repository mirroring ``InMemoryAssessmentRepo``."""

    def __init__(self, session_factory=None):
        self._sf = _get_session_factory(session_factory)

    def save(self, tenant_id: str, result: dict) -> None:
        check_id = result["check_id"]
        with self._sf() as session:
            _bind_rls(session, tenant_id)
            existing = session.get(RegAssessmentRecord, (tenant_id, check_id))
            if existing is None:
                session.add(
                    RegAssessmentRecord(
                        tenant_id=tenant_id,
                        check_id=check_id,
                        result_json=dict(result),
                        updated_at=_now_utc(),
                    )
                )
            else:
                existing.result_json = dict(result)
                existing.updated_at = _now_utc()
            session.commit()

    def get(self, tenant_id: str, check_id: str) -> dict | None:
        with self._sf() as session:
            _bind_rls(session, tenant_id)
            row = session.get(RegAssessmentRecord, (tenant_id, check_id))
            return dict(row.result_json) if row else None

    def list(self, tenant_id: str) -> list[dict]:
        with self._sf() as session:
            _bind_rls(session, tenant_id)
            rows = session.scalars(
                select(RegAssessmentRecord).where(RegAssessmentRecord.tenant_id == tenant_id)
            ).all()
            return [dict(r.result_json) for r in rows]
