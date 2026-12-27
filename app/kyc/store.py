"""PostgreSQL-backed store for KYC case files with RLS context enforcement (F-08)."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.db import SessionLocal, tenant_session

from .orm_models import KYCCaseFileORM
from .service import KYCCaseFile


class PostgresKYCCaseFileStore:
    """Durable multi-replica store for KYC case files scoped by tenant_id + RLS."""

    def __init__(self, session_factory=None) -> None:
        self._sf = session_factory or SessionLocal

    def save(self, tenant_id: str, case_file: KYCCaseFile) -> KYCCaseFile:
        payload = case_file.model_dump(mode="json")
        now = datetime.now(timezone.utc)
        with tenant_session(tenant_id, session_factory=self._sf) as session:
            existing = session.scalar(
                select(KYCCaseFileORM).where(
                    KYCCaseFileORM.tenant_id == tenant_id,
                    KYCCaseFileORM.case_id == case_file.case_id,
                )
            )
            if existing is None:
                session.add(
                    KYCCaseFileORM(
                        tenant_id=tenant_id,
                        case_id=case_file.case_id,
                        customer_ref=case_file.subject_ref,
                        payload_json=payload,
                        sha256_digest=case_file.case_sha256,
                        created_at=now,
                    )
                )
            else:
                existing.payload_json = payload
                existing.sha256_digest = case_file.case_sha256
            session.commit()
        return case_file

    def get(self, tenant_id: str, case_id: str) -> KYCCaseFile | None:
        with tenant_session(tenant_id, session_factory=self._sf) as session:
            row = session.scalar(
                select(KYCCaseFileORM).where(
                    KYCCaseFileORM.tenant_id == tenant_id,
                    KYCCaseFileORM.case_id == case_id,
                )
            )
            return KYCCaseFile.model_validate(row.payload_json) if row else None

    def list_cases(self, tenant_id: str, limit: int = 100) -> list[KYCCaseFile]:
        with tenant_session(tenant_id, session_factory=self._sf) as session:
            rows = session.scalars(
                select(KYCCaseFileORM)
                .where(KYCCaseFileORM.tenant_id == tenant_id)
                .order_by(KYCCaseFileORM.id.desc())
                .limit(limit)
            ).all()
            return [KYCCaseFile.model_validate(r.payload_json) for r in rows]
