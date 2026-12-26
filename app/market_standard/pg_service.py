"""PostgreSQL-backed Market Standard service (§8.2) surviving restarts & multi-replica."""
from __future__ import annotations

import hashlib
import json
import statistics
from datetime import datetime, timezone

from sqlalchemy import delete, select

from .orm_models import MarketStandardOptOutRecord, MarketStandardSubmissionRecord
from .service import (
    DEFAULT_CLAUSE_TEMPLATES,
    DEFAULT_MIN_K,
    ClauseTemplate,
    CohortSubmission,
    MarketStandardBenchmark,
    _quantile,
)


class PostgresMarketStandardService:
    """Multi-replica safe Market Standard store backed by SQLAlchemy/PostgreSQL."""

    def __init__(self, session_factory=None, *, min_k: int = DEFAULT_MIN_K) -> None:
        if min_k < DEFAULT_MIN_K:
            raise ValueError(f"k-anonymity threshold must be >= {DEFAULT_MIN_K}")
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        self._sf = session_factory
        self.min_k = min_k

    @staticmethod
    def _anon_key(tenant_id: str) -> str:
        return hashlib.sha256(f"market-standard:{tenant_id}".encode("utf-8")).hexdigest()

    def submit(self, tenant_id: str, sub: CohortSubmission) -> dict[str, object]:
        cohort = sub.cohort.strip().lower()
        anon = self._anon_key(tenant_id)
        with self._sf() as session:
            if not sub.opted_in:
                session.execute(
                    delete(MarketStandardSubmissionRecord).where(
                        MarketStandardSubmissionRecord.cohort == cohort,
                        MarketStandardSubmissionRecord.anon_tenant_hash == anon,
                    )
                )
                session.commit()
                return {"cohort": cohort, "opted_in": False}
            existing = session.scalar(
                select(MarketStandardSubmissionRecord).where(
                    MarketStandardSubmissionRecord.cohort == cohort,
                    MarketStandardSubmissionRecord.anon_tenant_hash == anon,
                )
            )
            if existing is None:
                session.add(
                    MarketStandardSubmissionRecord(
                        cohort=cohort,
                        anon_tenant_hash=anon,
                        control_coverage_pct=sub.control_coverage_pct,
                        median_remediation_days=sub.median_remediation_days,
                        verified_evidence_pct=sub.verified_evidence_pct,
                    )
                )
            else:
                existing.control_coverage_pct = sub.control_coverage_pct
                existing.median_remediation_days = sub.median_remediation_days
                existing.verified_evidence_pct = sub.verified_evidence_pct
                existing.updated_at = datetime.now(timezone.utc)
            session.commit()
            return {"cohort": cohort, "opted_in": True}

    def benchmark(self, cohort: str) -> MarketStandardBenchmark:
        key = cohort.strip().lower()
        now = datetime.now(timezone.utc).isoformat()
        with self._sf() as session:
            rows = list(
                session.scalars(
                    select(MarketStandardSubmissionRecord).where(
                        MarketStandardSubmissionRecord.cohort == key
                    )
                ).all()
            )
        if len(rows) < self.min_k:
            payload = {
                "cohort": key,
                "status": "SUPPRESSED_K_ANONYMITY",
                "participant_count": None,
                "min_k": self.min_k,
                "control_coverage_median": None,
                "control_coverage_p25": None,
                "control_coverage_p75": None,
                "remediation_days_median": None,
                "verified_evidence_median": None,
                "computed_at": now,
            }
        else:
            cov = sorted(r.control_coverage_pct for r in rows)
            rem = [r.median_remediation_days for r in rows]
            ev = [r.verified_evidence_pct for r in rows]
            payload = {
                "cohort": key,
                "status": "PUBLISHED",
                "participant_count": len(rows),
                "min_k": self.min_k,
                "control_coverage_median": round(statistics.median(cov), 2),
                "control_coverage_p25": _quantile(cov, 0.25),
                "control_coverage_p75": _quantile(cov, 0.75),
                "remediation_days_median": round(statistics.median(rem), 2),
                "verified_evidence_median": round(statistics.median(ev), 2),
                "computed_at": now,
            }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        return MarketStandardBenchmark(**payload, digest_sha256=digest)

    def list_clause_templates(self, *, cohort: str | None = None) -> list[ClauseTemplate]:
        if not cohort:
            return list(DEFAULT_CLAUSE_TEMPLATES)
        c = cohort.strip().lower()
        return [t for t in DEFAULT_CLAUSE_TEMPLATES if t.cohort == c]

    def set_segment_opt_out(self, tenant_id: str, segment: str, *, excluded: bool) -> list[str]:
        seg = segment.strip().lower()
        if not seg:
            raise ValueError("segment must be non-empty")
        anon = self._anon_key(tenant_id)
        with self._sf() as session:
            if excluded:
                exists = session.scalar(
                    select(MarketStandardOptOutRecord.id).where(
                        MarketStandardOptOutRecord.anon_tenant_hash == anon,
                        MarketStandardOptOutRecord.segment == seg,
                    )
                )
                if exists is None:
                    session.add(MarketStandardOptOutRecord(anon_tenant_hash=anon, segment=seg))
            else:
                session.execute(
                    delete(MarketStandardOptOutRecord).where(
                        MarketStandardOptOutRecord.anon_tenant_hash == anon,
                        MarketStandardOptOutRecord.segment == seg,
                    )
                )
            session.commit()
            rows = session.scalars(
                select(MarketStandardOptOutRecord.segment).where(
                    MarketStandardOptOutRecord.anon_tenant_hash == anon
                )
            ).all()
            return sorted(rows)

    def get_opt_outs(self, tenant_id: str) -> list[str]:
        anon = self._anon_key(tenant_id)
        with self._sf() as session:
            rows = session.scalars(
                select(MarketStandardOptOutRecord.segment).where(
                    MarketStandardOptOutRecord.anon_tenant_hash == anon
                )
            ).all()
            return sorted(rows)
