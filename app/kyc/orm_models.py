"""SQLAlchemy ORM model for persistent KYC case files with PostgreSQL RLS (F-08)."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

_JSON_TYPE = JSON().with_variant(JSONB(), "postgresql")


class KYCCaseFileORM(Base):
    __tablename__ = "kyc_case_files"
    __table_args__ = (
        UniqueConstraint("tenant_id", "case_id", name="uq_kyc_case_tenant_case"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    case_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    customer_ref: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    payload_json: Mapped[dict] = mapped_column(_JSON_TYPE, nullable=False, default=dict)
    sha256_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
