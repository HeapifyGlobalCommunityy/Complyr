"""SQLAlchemy ORM models backing persistent Regulation, Compliance, and Export repositories.

Uses ``JSON().with_variant(JSONB(), "postgresql")`` so models run cleanly on both
PostgreSQL (production) and SQLite (fast host-side unit/integration tests).
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class RegRegulationRecord(Base):
    __tablename__ = "reg_regulations"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    regulation_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    payload_json: Mapped[dict] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc, onupdate=_now_utc)


class RegClauseRecord(Base):
    __tablename__ = "reg_clauses"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    regulation_id: Mapped[str] = mapped_column(String(120), primary_key=True, index=True)
    clause_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    payload_json: Mapped[dict] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc, onupdate=_now_utc)


class RegObligationRecord(Base):
    __tablename__ = "reg_obligations"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    regulation_id: Mapped[str] = mapped_column(String(120), primary_key=True, index=True)
    obligation_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    payload_json: Mapped[dict] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc, onupdate=_now_utc)


class RegIngestionJobRecord(Base):
    __tablename__ = "reg_ingestion_jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_reg_job_tenant_idem"),
    )

    job_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc, onupdate=_now_utc)


class RegBackgroundJobRecord(Base):
    """Durable compliance request queue; lease token fences stale workers."""

    __tablename__ = "reg_background_jobs"

    job_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    request_json: Mapped[dict] = mapped_column(JSONType)
    payload_json: Mapped[dict] = mapped_column(JSONType)
    lease_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc)


class RegAuditEventRecord(Base):
    __tablename__ = "reg_audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    event_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    payload_json: Mapped[dict] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc)


class RegTenantProfileRecord(Base):
    __tablename__ = "reg_tenant_profiles"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    profile_json: Mapped[dict] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc, onupdate=_now_utc)


class RegAssessmentRecord(Base):
    __tablename__ = "reg_assessments"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    check_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    result_json: Mapped[dict] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc, onupdate=_now_utc)


class ExportBundleRecord(Base):
    """Metadata & integrity hash for immutable regulator/board PDF+ZIP export packs."""
    __tablename__ = "export_bundles"

    export_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    export_type: Mapped[str] = mapped_column(String(50), default="regulator_pack")
    title: Mapped[str] = mapped_column(String(300))
    object_key: Mapped[str] = mapped_column(String(500))
    bundle_sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    pii_redacted: Mapped[bool] = mapped_column(Boolean, default=True)
    requested_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    manifest_json: Mapped[dict] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc)
