from datetime import datetime, timezone
import json

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def now_utc():
    return datetime.now(timezone.utc)


class SemanticDiffJob(Base):
    __tablename__ = "semantic_diff_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    base_version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    new_version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(50), default="PENDING")  # PENDING, RUNNING, COMPLETED, FAILED
    total_changes_detected: Mapped[int] = mapped_column(Integer, default=0)
    model_used: Mapped[str] = mapped_column(String(100), default="nvidia/llama-3.1-nemotron-70b-instruct")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    items: Mapped[list["SemanticDiffItem"]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="SemanticDiffItem.id"
    )


class SemanticDiffItem(Base):
    __tablename__ = "semantic_diff_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("semantic_diff_jobs.id", ondelete="CASCADE"), index=True)

    # Categories: NEW_OBLIGATION, PROHIBITED_ACTION, THRESHOLD_CHANGE, MODALITY_CHANGE,
    # DEFINITION_CHANGE, RELAXATION_OR_REMOVAL, DEADLINE_CHANGE
    change_category: Mapped[str] = mapped_column(String(100), index=True)

    # Modality: DISCRETIONARY_TO_MANDATORY, MANDATORY_TO_DISCRETIONARY, NEW_MANDATORY, PROHIBITION, RELAXED, UNCHANGED
    modality_shift: Mapped[str] = mapped_column(String(100), default="UNKNOWN")

    clause_reference: Mapped[str] = mapped_column(String(200), index=True)  # e.g., "Chapter III, Section 3(a)"
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str] = mapped_column(Text)
    details_json: Mapped[str] = mapped_column(Text, default="{}")

    # Precise citation span in Base Document (Version A)
    base_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_text_span: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Precise citation span in New Document (Version B)
    new_page: Mapped[int] = mapped_column(Integer)
    new_char_start: Mapped[int] = mapped_column(Integer)
    new_char_end: Mapped[int] = mapped_column(Integer)
    new_text_span: Mapped[str] = mapped_column(Text)

    # Grounding & Confidence (aligned with Complyr Engineering Principle #1 & #3)
    confidence_score: Mapped[float] = mapped_column(Float, default=1.0)
    requires_human_review: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    job: Mapped[SemanticDiffJob] = relationship(back_populates="items")

    @property
    def details(self) -> dict:
        try:
            return json.loads(self.details_json)
        except Exception:
            return {}
