"""Opt-in anonymized NBFC cohort benchmarking enforcing strict k-anonymity (k >= 10).

Never exposes individual tenant identities, raw counts below ``min_k``, or
tenant-submitted outliers. Only aggregates opted-in cohorts across at least
``min_k`` distinct tenants (default 10; configurable up to 15+).
"""
from __future__ import annotations

import hashlib
import json
import statistics
import threading
from datetime import datetime, timezone

from pydantic import BaseModel, Field

DEFAULT_MIN_K = 10


class CohortSubmission(BaseModel):
    cohort: str = Field(..., min_length=2, max_length=64, description="e.g. nbfc-ml-digital-lending")
    opted_in: bool = True
    control_coverage_pct: float = Field(..., ge=0.0, le=100.0)
    median_remediation_days: float = Field(..., ge=0.0, le=3650.0)
    verified_evidence_pct: float = Field(..., ge=0.0, le=100.0)


class ClauseTemplate(BaseModel):
    template_id: str
    title: str
    cohort: str
    signal_type: str = "MARKET_PRACTICE"  # Never labeled RBI_APPROVED
    adoption_note: str
    clause_text: str
    disclaimer: str = "Anonymized peer pattern only — not RBI approval or legal advice."


DEFAULT_CLAUSE_TEMPLATES: tuple[ClauseTemplate, ...] = (
    ClauseTemplate(
        template_id="CLS-LSP-LOC-01",
        title="LSP India Data Localization Addendum",
        cohort="nbfc-ml-digital-lending",
        adoption_note="Commonly included in Lending Service Provider master agreements.",
        clause_text="All borrower personal and loan-servicing data processed by the Service Provider shall be stored exclusively on servers located within India.",
    ),
    ClauseTemplate(
        template_id="CLS-DLA-KFS-01",
        title="Digital Lending Key Fact Statement (KFS) Disclosure",
        cohort="nbfc-ml-digital-lending",
        adoption_note="Used to align onboarding UI flows with borrower-disclosure reviews.",
        clause_text="Before loan execution, the Borrower shall receive a standardized Key Fact Statement disclosing APR, recovery mechanism, and grievance officer details.",
    ),
    ClauseTemplate(
        template_id="CLS-VCIP-AUD-01",
        title="V-CIP Concurrent Audit & Spoof-Check Control",
        cohort="nbfc-kyc-vcip",
        adoption_note="Common operational clause between NBFCs and KYC infrastructure vendors.",
        clause_text="Vendor shall retain geo-tagged, timestamped V-CIP session logs with liveness verification results for concurrent audit inspection.",
    ),
)


class MarketStandardBenchmark(BaseModel):
    cohort: str
    status: str  # PUBLISHED | SUPPRESSED_K_ANONYMITY
    participant_count: int | None = None
    min_k: int
    control_coverage_median: float | None = None
    control_coverage_p25: float | None = None
    control_coverage_p75: float | None = None
    remediation_days_median: float | None = None
    verified_evidence_median: float | None = None
    computed_at: str
    digest_sha256: str


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    idx = (len(sorted_vals) - 1) * q
    lo = int(idx)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = idx - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 2)


class MarketStandardService:
    """Thread-safe in-memory benchmark store (swap with Postgres table in prod)."""

    def __init__(self, *, min_k: int = DEFAULT_MIN_K) -> None:
        if min_k < DEFAULT_MIN_K:
            raise ValueError(f"k-anonymity threshold must be >= {DEFAULT_MIN_K}")
        self.min_k = min_k
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, CohortSubmission]] = {}
        self._opt_outs: dict[str, set[str]] = {}

    @staticmethod
    def _anon_key(tenant_id: str) -> str:
        return hashlib.sha256(f"market-standard:{tenant_id}".encode("utf-8")).hexdigest()

    def submit(self, tenant_id: str, sub: CohortSubmission) -> dict[str, object]:
        cohort = sub.cohort.strip().lower()
        anon = self._anon_key(tenant_id)
        with self._lock:
            bucket = self._data.setdefault(cohort, {})
            if not sub.opted_in:
                bucket.pop(anon, None)
                return {"cohort": cohort, "opted_in": False}
            bucket[anon] = sub
            return {"cohort": cohort, "opted_in": True}

    def benchmark(self, cohort: str) -> MarketStandardBenchmark:
        key = cohort.strip().lower()
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            subs = list(self._data.get(key, {}).values())

        if len(subs) < self.min_k:
            # Suppress exact participant count to prevent inference attacks.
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
            cov = sorted(s.control_coverage_pct for s in subs)
            rem = [s.median_remediation_days for s in subs]
            ev = [s.verified_evidence_pct for s in subs]
            payload = {
                "cohort": key,
                "status": "PUBLISHED",
                "participant_count": len(subs),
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
        with self._lock:
            s = self._opt_outs.setdefault(anon, set())
            if excluded:
                s.add(seg)
            else:
                s.discard(seg)
            return sorted(s)

    def get_opt_outs(self, tenant_id: str) -> list[str]:
        anon = self._anon_key(tenant_id)
        with self._lock:
            return sorted(self._opt_outs.get(anon, set()))
