"""PostgreSQL-backed Assurance Portal service (§8.3) surviving restarts & multi-replica."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .orm_models import (
    AssuranceExceptionRecord,
    AssuranceGrantRecord,
    AssuranceSampleRecord,
)
from .service import AssuranceGrant, AssuranceGrantRequest, IssuedAssuranceGrant


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _to_grant(row: AssuranceGrantRecord) -> AssuranceGrant:
    return AssuranceGrant(
        grant_id=row.grant_id,
        tenant_id=row.tenant_id,
        viewer_email=row.viewer_email,
        viewer_role=row.viewer_role,  # type: ignore[arg-type]
        allowed_export_ids=list(row.allowed_export_ids or []),
        read_only=bool(row.read_only),
        purpose=row.purpose,
        created_at=_as_utc(row.created_at).isoformat(),
        expires_at=_as_utc(row.expires_at).isoformat(),
        revoked=bool(row.revoked),
        token_preview=row.token_preview,
    )


class PostgresAssurancePortalService:
    """Multi-replica safe Assurance Portal store backed by SQLAlchemy/PostgreSQL."""

    def __init__(self, session_factory=None) -> None:
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        self._sf = session_factory

    @staticmethod
    def _hash_token(raw: str) -> str:
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def create_grant(
        self, tenant_id: str, req: AssuranceGrantRequest, *, now: datetime | None = None
    ) -> IssuedAssuranceGrant:
        ts = now or datetime.now(timezone.utc)
        raw_token = f"ap_{secrets.token_urlsafe(32)}"
        grant_id = f"GRT-{secrets.token_hex(6).upper()}"
        row = AssuranceGrantRecord(
            grant_id=grant_id,
            tenant_id=tenant_id,
            viewer_email=req.viewer_email.strip().lower(),
            viewer_role=req.viewer_role,
            allowed_export_ids=sorted({x.strip() for x in req.allowed_export_ids if x.strip()}),
            read_only=True,
            purpose=req.purpose.strip(),
            token_preview=f"{raw_token[:10]}...",
            token_hash=self._hash_token(raw_token),
            revoked=False,
            created_at=ts,
            expires_at=ts + timedelta(hours=req.ttl_hours),
        )
        with self._sf() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            session.add(row)
            session.commit()
            return IssuedAssuranceGrant(**_to_grant(row).model_dump(), portal_token=raw_token)

    def list_grants(self, tenant_id: str) -> list[AssuranceGrant]:
        with self._sf() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            rows = session.scalars(
                select(AssuranceGrantRecord).where(AssuranceGrantRecord.tenant_id == tenant_id)
            ).all()
            return [_to_grant(r) for r in rows]

    def revoke_grant(self, tenant_id: str, grant_id: str) -> AssuranceGrant | None:
        with self._sf() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            row = session.scalar(
                select(AssuranceGrantRecord).where(
                    AssuranceGrantRecord.grant_id == grant_id,
                    AssuranceGrantRecord.tenant_id == tenant_id,
                )
            )
            if row is None:
                return None
            row.revoked = True
            session.commit()
            return _to_grant(row)

    def verify_token(
        self,
        raw_token: str,
        *,
        export_id: str | None = None,
        tenant_id: str | None = None,
        now: datetime | None = None,
    ) -> AssuranceGrant | None:
        ts = now or datetime.now(timezone.utc)
        th = self._hash_token((raw_token or "").strip())
        with self._sf() as session:
            if tenant_id is not None:
                from app.db import set_tenant_context

                set_tenant_context(session, tenant_id)
            stmt = select(AssuranceGrantRecord).where(AssuranceGrantRecord.token_hash == th)
            if tenant_id is not None:
                stmt = stmt.where(AssuranceGrantRecord.tenant_id == tenant_id)
            row = session.scalar(stmt)
            if row is None or row.revoked or _as_utc(row.expires_at) <= ts:
                return None
            allowed = list(row.allowed_export_ids or [])
            if export_id is not None and allowed and export_id not in allowed:
                return None
            return _to_grant(row)

    def create_sample(
        self, tenant_id: str, population_ids: list[str], *, sample_size: int, seed: str = "audit-v1"
    ) -> dict:
        clean = sorted({x.strip() for x in population_ids if x.strip()})
        if not clean:
            raise ValueError("population_ids must be non-empty")
        k = max(1, min(int(sample_size), len(clean)))
        ranked = sorted(clean, key=lambda item: hashlib.sha256(f"{seed}:{item}".encode("utf-8")).hexdigest())
        selected = sorted(ranked[:k])
        digest = hashlib.sha256("|".join(selected).encode("utf-8")).hexdigest()
        row = AssuranceSampleRecord(
            sample_id=f"SMP-{secrets.token_hex(5).upper()}",
            tenant_id=tenant_id,
            population_size=len(clean),
            sample_size=k,
            seed=seed,
            selected_ids=selected,
            sample_sha256=digest,
            created_at=datetime.now(timezone.utc),
        )
        with self._sf() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            session.add(row)
            session.commit()
            return {
                "sample_id": row.sample_id,
                "tenant_id": row.tenant_id,
                "population_size": row.population_size,
                "sample_size": row.sample_size,
                "seed": row.seed,
                "selected_ids": list(row.selected_ids),
                "sample_sha256": row.sample_sha256,
                "created_at": _as_utc(row.created_at).isoformat(),
            }

    def list_samples(self, tenant_id: str) -> list[dict]:
        with self._sf() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            rows = session.scalars(
                select(AssuranceSampleRecord).where(AssuranceSampleRecord.tenant_id == tenant_id)
            ).all()
            return [
                {
                    "sample_id": r.sample_id,
                    "tenant_id": r.tenant_id,
                    "population_size": r.population_size,
                    "sample_size": r.sample_size,
                    "seed": r.seed,
                    "selected_ids": list(r.selected_ids),
                    "sample_sha256": r.sample_sha256,
                    "created_at": _as_utc(r.created_at).isoformat(),
                }
                for r in rows
            ]

    def log_exception(
        self, tenant_id: str, *, reference_id: str, severity: str, summary: str, raised_by: str
    ) -> dict:
        now = datetime.now(timezone.utc)
        row = AssuranceExceptionRecord(
            exception_id=f"EXC-{secrets.token_hex(5).upper()}",
            tenant_id=tenant_id,
            reference_id=reference_id.strip(),
            severity=severity.strip().upper(),
            summary=summary.strip(),
            raised_by=raised_by.strip(),
            status="OPEN",
            resolution_notes=None,
            created_at=now,
            updated_at=now,
        )
        with self._sf() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            session.add(row)
            session.commit()
            return self._exc_dict(row)

    @staticmethod
    def _exc_dict(r: AssuranceExceptionRecord) -> dict:
        return {
            "exception_id": r.exception_id,
            "tenant_id": r.tenant_id,
            "reference_id": r.reference_id,
            "severity": r.severity,
            "summary": r.summary,
            "raised_by": r.raised_by,
            "status": r.status,
            "resolution_notes": r.resolution_notes,
            "created_at": _as_utc(r.created_at).isoformat(),
            "updated_at": _as_utc(r.updated_at).isoformat(),
        }

    def list_exceptions(self, tenant_id: str) -> list[dict]:
        with self._sf() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            rows = session.scalars(
                select(AssuranceExceptionRecord).where(AssuranceExceptionRecord.tenant_id == tenant_id)
            ).all()
            return [self._exc_dict(r) for r in rows]

    def resolve_exception(
        self, tenant_id: str, exception_id: str, *, status: str, resolution_notes: str
    ) -> dict | None:
        st = status.strip().upper()
        if st not in {"OPEN", "ACCEPTED_RISK", "REMEDIATED", "CLOSED"}:
            raise ValueError("Invalid exception status")
        with self._sf() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            row = session.scalar(
                select(AssuranceExceptionRecord).where(
                    AssuranceExceptionRecord.exception_id == exception_id,
                    AssuranceExceptionRecord.tenant_id == tenant_id,
                )
            )
            if row is None:
                return None
            row.status = st
            row.resolution_notes = resolution_notes.strip()
            row.updated_at = datetime.now(timezone.utc)
            session.commit()
            return self._exc_dict(row)
