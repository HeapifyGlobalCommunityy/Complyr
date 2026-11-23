"""Layer 1: cheap, exact checks. No LLM."""
from __future__ import annotations
import re
from datetime import date
from difflib import SequenceMatcher
from typing import Any

from .ports import Clause, CorpusRepo, TenantGraphRepo
from .schemas import Citation, CitationResult

QUOTE_MIN_SCORE = 0.85
HARD_ISSUES = {"DOC_NOT_FOUND", "CLAUSE_NOT_FOUND", "QUOTE_MISMATCH", "SUPERSEDED", "WITHDRAWN"}


def _norm(s: str) -> str:
    s = re.sub(r"[^\w\s%.\-]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def quote_score(quote: str, clause_text: str) -> float:
    """1.0 if the quote appears verbatim (after normalisation), else best fuzzy window match."""
    q, c = _norm(quote), _norm(clause_text)
    if not q:
        return 0.0
    if q in c:
        return 1.0
    qw, cw = q.split(), c.split()
    n = len(qw)
    if n >= len(cw):
        return SequenceMatcher(None, q, c).ratio()
    return max(SequenceMatcher(None, qw, cw[i:i + n]).ratio() for i in range(len(cw) - n + 1))


async def verify_citation(cite: Citation, corpus: CorpusRepo, as_of: date | None = None) -> CitationResult:
    res = CitationResult(document_id=cite.document_id, clause_id=cite.clause_id, ok=True)
    doc = await corpus.get_document(cite.document_id)
    if doc is None:
        res.issues.append("DOC_NOT_FOUND")
    else:
        if doc.status == "superseded":
            res.issues.append("SUPERSEDED")
        elif doc.status == "withdrawn":
            res.issues.append("WITHDRAWN")
        ref = as_of or date.today()
        if doc.effective_date and doc.effective_date > ref:
            res.issues.append("NOT_YET_EFFECTIVE")
        if cite.effective_date and doc.effective_date and cite.effective_date != doc.effective_date:
            res.issues.append("DATE_MISMATCH")

        clause = await corpus.get_clause(cite.document_id, cite.clause_id)
        if clause is None:
            res.issues.append("CLAUSE_NOT_FOUND")
        else:
            if cite.page and clause.page and cite.page != clause.page:
                res.issues.append("PAGE_MISMATCH")
            if cite.quote:
                res.quote_score = round(quote_score(cite.quote, clause.text), 3)
                if res.quote_score < QUOTE_MIN_SCORE:
                    res.issues.append("QUOTE_MISMATCH")

    res.hard_failure = any(i in HARD_ISSUES for i in res.issues)
    res.ok = not res.issues
    return res


async def check_tenant_scope(tenant_id: str, entities: list[dict], graph: TenantGraphRepo) -> list[str]:
    """Every mapped entity must exist inside THIS tenant's graph (cross-tenant leak guard)."""
    bad = []
    for e in entities:
        if not await graph.entity_exists(tenant_id, e["type"], e["id"]):
            bad.append(f"ENTITY_NOT_IN_TENANT:{e['type']}:{e['id']}")
    return bad


def check_applicability(clause: Clause, profile: dict[str, Any]) -> list[str]:
    """Rule-based applicability. Code decides this, not the LLM."""
    a, issues = clause.applicability, []
    if not a or not profile:
        return issues
    if a.get("layers") and profile.get("layer") not in a["layers"]:
        issues.append(f"NOT_APPLICABLE_LAYER:{clause.document_id}/{clause.id}")
    if a.get("products") and not set(a["products"]) & set(profile.get("products", [])):
        issues.append(f"NOT_APPLICABLE_PRODUCT:{clause.document_id}/{clause.id}")
    if a.get("requires_outsourcing") and not profile.get("uses_outsourcing", False):
        issues.append(f"NOT_APPLICABLE_OUTSOURCING:{clause.document_id}/{clause.id}")
    return issues


def check_evidence(ctx: dict[str, Any]) -> list[str]:
    """Hash integrity, timestamps inside the audit period, sign-off present."""
    issues = []
    period = ctx.get("period") or {}
    start, end = period.get("start"), period.get("end")
    for a in ctx.get("artefacts", []):
        if a.get("sha256") != a.get("stored_sha256"):
            issues.append(f"HASH_MISMATCH:{a.get('id')}")
        ts = a.get("timestamp")
        if ts and start and end and not (start <= ts <= end):   # ISO strings compare correctly
            issues.append(f"OUT_OF_PERIOD:{a.get('id')}")
    if ctx.get("require_signoff", True) and not ctx.get("signoff"):
        issues.append("MISSING_SIGNOFF")
    return issues


# ---------- Brief-driven governance checks ----------
FORBIDDEN_PATTERNS = [
    r"rbi[\s-]*(approved|endorsed|certified)", r"(approved|endorsed|certified)\s+by\s+rbi",
    r"rbi\s+node", r"official\s+rbi\s+(integration|partner)",
    r"zero\s+hallucination", r"guaranteed?\s+compliant", r"100\s*%\s*compliant",
    r"no\s+data\s+ever\s+(leaves|reaches)",
]


def check_forbidden_claims(text: str) -> list[str]:
    """Claims Complyr must never make (brief 8.3, 8.4, 8.6, 12.7)."""
    low = text.lower()
    return [f"FORBIDDEN_CLAIM:{m.group(0)}" for pat in FORBIDDEN_PATTERNS
            if (m := re.search(pat, low))]


def check_market_practice(mp: dict[str, Any], min_cohort: int = 10) -> list[str]:
    """Peer insights only with a large enough cohort (k-anonymity, brief 8.2)."""
    return [] if mp.get("cohort_size", 0) >= min_cohort else [f"COHORT_TOO_SMALL:{mp.get('cohort_size', 0)}"]


def parse_ref(ref: str) -> Citation:
    """'rbi:12957#clause-2' -> Citation(document_id='rbi:12957', clause_id='clause-2')."""
    doc, _, clause = ref.partition("#")
    if not doc or not clause:
        raise ValueError(f"Bad citation reference: {ref!r}")
    return Citation(document_id=doc, clause_id=clause)
