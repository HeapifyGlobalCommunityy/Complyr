"""Read-only, time-bound, least-privilege Assurance Portal grants for external reviewers.

Allows NBFCs to grant auditors, legal counsel, board committees, and RBI
inspectors scoped, revocable, expiring access to selected evidence packs and
audit trails — never write permissions or full-tenant access.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field

ViewerRole = Literal["STATUTORY_AUDITOR", "LEGAL_COUNSEL", "BOARD_COMMITTEE", "RBI_INSPECTOR"]
MAX_GRANT_HOURS = 24 * 30  # 30 days hard cap


class AssuranceGrantRequest(BaseModel):
    viewer_email: str = Field(..., min_length=3, max_length=254)
    viewer_role: ViewerRole
    allowed_export_ids: list[str] = Field(default_factory=list, max_length=100)
    ttl_hours: int = Field(default=72, ge=1, le=MAX_GRANT_HOURS)
    purpose: str = Field(..., min_length=5, max_length=300)


class AssuranceGrant(BaseModel):
    grant_id: str
    tenant_id: str
    viewer_email: str
    viewer_role: ViewerRole
    allowed_export_ids: list[str]
    read_only: bool = True
    purpose: str
    created_at: str
    expires_at: str
    revoked: bool = False
    token_preview: str


class IssuedAssuranceGrant(AssuranceGrant):
    portal_token: str  # returned exactly once at creation time


class AssurancePortalService:
    """Manages time-bound, SHA-256 hashed external Assurance Portal grants."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._grants: dict[str, dict] = {}
        self._token_index: dict[str, str] = {}
        self._samples: dict[str, list[dict]] = {}
        self._exceptions: dict[str, dict[str, dict]] = {}

    @staticmethod
    def _hash_token(raw: str) -> str:
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def create_grant(self, tenant_id: str, req: AssuranceGrantRequest, *, now: datetime | None = None) -> IssuedAssuranceGrant:
        ts = now or datetime.now(timezone.utc)
        raw_token = f"ap_{secrets.token_urlsafe(32)}"
        grant_id = f"GRT-{secrets.token_hex(6).upper()}"
        record = {
            "grant_id": grant_id,
            "tenant_id": tenant_id,
            "viewer_email": req.viewer_email.strip().lower(),
            "viewer_role": req.viewer_role,
            "allowed_export_ids": sorted({x.strip() for x in req.allowed_export_ids if x.strip()}),
            "read_only": True,
            "purpose": req.purpose.strip(),
            "created_at": ts.isoformat(),
            "expires_at": (ts + timedelta(hours=req.ttl_hours)).isoformat(),
            "revoked": False,
            "token_preview": f"{raw_token[:10]}...",
            "token_hash": self._hash_token(raw_token),
        }
        with self._lock:
            self._grants[grant_id] = record
            self._token_index[record["token_hash"]] = grant_id
        public = {k: v for k, v in record.items() if k != "token_hash"}
        return IssuedAssuranceGrant(**public, portal_token=raw_token)

    def list_grants(self, tenant_id: str) -> list[AssuranceGrant]:
        with self._lock:
            rows = [
                AssuranceGrant(**{k: v for k, v in rec.items() if k != "token_hash"})
                for rec in self._grants.values()
                if rec["tenant_id"] == tenant_id
            ]
        return rows

    def revoke_grant(self, tenant_id: str, grant_id: str) -> AssuranceGrant | None:
        with self._lock:
            rec = self._grants.get(grant_id)
            if rec is None or rec["tenant_id"] != tenant_id:
                return None
            rec["revoked"] = True
            return AssuranceGrant(**{k: v for k, v in rec.items() if k != "token_hash"})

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
        with self._lock:
            gid = self._token_index.get(th)
            if not gid:
                return None
            rec = self._grants.get(gid)
            if rec is None or rec["revoked"]:
                return None
            if tenant_id is not None and rec["tenant_id"] != tenant_id:
                return None
            if datetime.fromisoformat(rec["expires_at"]) <= ts:
                return None
            if export_id is not None and rec["allowed_export_ids"] and export_id not in rec["allowed_export_ids"]:
                return None
            return AssuranceGrant(**{k: v for k, v in rec.items() if k != "token_hash"})

    def create_sample(self, tenant_id: str, population_ids: list[str], *, sample_size: int, seed: str = "audit-v1") -> dict:
        clean = sorted({x.strip() for x in population_ids if x.strip()})
        if not clean:
            raise ValueError("population_ids must be non-empty")
        k = max(1, min(int(sample_size), len(clean)))
        # Deterministic, reproducible audit selection ordered by SHA-256(seed:id)
        ranked = sorted(clean, key=lambda item: hashlib.sha256(f"{seed}:{item}".encode("utf-8")).hexdigest())
        selected = sorted(ranked[:k])
        digest = hashlib.sha256("|".join(selected).encode("utf-8")).hexdigest()
        record = {
            "sample_id": f"SMP-{secrets.token_hex(5).upper()}",
            "tenant_id": tenant_id,
            "population_size": len(clean),
            "sample_size": k,
            "seed": seed,
            "selected_ids": selected,
            "sample_sha256": digest,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            self._samples.setdefault(tenant_id, []).append(record)
        return record

    def list_samples(self, tenant_id: str) -> list[dict]:
        with self._lock:
            return list(self._samples.get(tenant_id, []))

    def log_exception(self, tenant_id: str, *, reference_id: str, severity: str, summary: str, raised_by: str) -> dict:
        exc_id = f"EXC-{secrets.token_hex(5).upper()}"
        record = {
            "exception_id": exc_id,
            "tenant_id": tenant_id,
            "reference_id": reference_id.strip(),
            "severity": severity.strip().upper(),
            "summary": summary.strip(),
            "raised_by": raised_by.strip(),
            "status": "OPEN",
            "resolution_notes": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            self._exceptions.setdefault(tenant_id, {})[exc_id] = record
        return record

    def list_exceptions(self, tenant_id: str) -> list[dict]:
        with self._lock:
            return list(self._exceptions.get(tenant_id, {}).values())

    def resolve_exception(self, tenant_id: str, exception_id: str, *, status: str, resolution_notes: str) -> dict | None:
        st = status.strip().upper()
        if st not in {"OPEN", "ACCEPTED_RISK", "REMEDIATED", "CLOSED"}:
            raise ValueError("Invalid exception status")
        with self._lock:
            rec = self._exceptions.get(tenant_id, {}).get(exception_id)
            if rec is None:
                return None
            rec["status"] = st
            rec["resolution_notes"] = resolution_notes.strip()
            rec["updated_at"] = datetime.now(timezone.utc).isoformat()
            return dict(rec)
