"""SQLAlchemy ORM models for persistent Market Standard benchmarking (§8.2)."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class MarketStandardSubmissionRecord(Base):
    __tablename__ = "market_standard_submissions"
    __table_args__ = (UniqueConstraint("cohort", "anon_tenant_hash", name="uq_ms_cohort_tenant"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cohort: Mapped[str] = mapped_column(String(64), index=True)
    anon_tenant_hash: Mapped[str] = mapped_column(String(64), index=True)
    control_coverage_pct: Mapped[float] = mapped_column(Float)
    median_remediation_days: Mapped[float] = mapped_column(Float)
    verified_evidence_pct: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc, onupdate=_now_utc)


class MarketStandardOptOutRecord(Base):
    __tablename__ = "market_standard_opt_outs"
    __table_args__ = (UniqueConstraint("anon_tenant_hash", "segment", name="uq_ms_optout_tenant_seg"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    anon_tenant_hash: Mapped[str] = mapped_column(String(64), index=True)
    segment: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now_utc)
