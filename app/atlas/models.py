"""Durable Atlas source artifacts and reviewable mappings (not regulatory truth)."""
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.obligation_graph.models import JSONType, now_utc


class AtlasImport(Base):
    __tablename__ = "atlas_imports"
    __table_args__ = (UniqueConstraint("tenant_id", "import_key", name="uq_atlas_import_key"),)

    import_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    import_key: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(200))
    source_kind: Mapped[str] = mapped_column(String(40))
    content_sha256: Mapped[str] = mapped_column(String(64))
    content_bytes: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(String(30), index=True, default="QUEUED")
    parser_version: Mapped[str] = mapped_column(String(40))
    diagnostics: Mapped[dict] = mapped_column(JSONType, default=dict)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class AtlasMapping(Base):
    __tablename__ = "atlas_mappings"

    mapping_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    import_id: Mapped[str] = mapped_column(ForeignKey("atlas_imports.import_id"), index=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(30), default="PENDING_REVIEW")
    confidence: Mapped[float] = mapped_column(Float)
    payload_json: Mapped[dict] = mapped_column(JSONType)
    review_json: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
