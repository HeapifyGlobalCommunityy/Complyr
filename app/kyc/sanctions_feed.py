"""Sanctions & adverse-media delta-feed normalizer (OpenSanctions, UN, OFAC, UAPA)."""
from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, Field

SanctionsListSource = Literal["OPENSANCTIONS", "UN", "OFAC", "UAPA_MHA"]


class SanctionsEntry(BaseModel):
    entry_id: str
    source: SanctionsListSource
    name: str = Field(..., min_length=1)
    aliases: list[str] = Field(default_factory=list)
    entity_type: str = "PERSON"  # PERSON | ORGANIZATION
    country: str | None = None


class SanctionsSnapshot(BaseModel):
    source: SanctionsListSource
    entry_count: int
    snapshot_sha256: str
    entries: list[SanctionsEntry]


def normalize_sanctions_batch(source: SanctionsListSource, raw_rows: list[dict]) -> SanctionsSnapshot:
    """Normalize heterogeneous sanctions rows into a hash-verified snapshot."""
    entries: list[SanctionsEntry] = []
    for idx, row in enumerate(raw_rows):
        name = str(row.get("name") or row.get("caption") or "").strip()
        if not name:
            continue
        aliases = [str(a).strip() for a in (row.get("aliases") or []) if str(a).strip()]
        entries.append(
            SanctionsEntry(
                entry_id=str(row.get("id") or f"{source}-{idx}"),
                source=source,
                name=name,
                aliases=aliases,
                entity_type=str(row.get("entity_type") or "PERSON").upper(),
                country=str(row["country"]).upper() if row.get("country") else None,
            )
        )
    digest = hashlib.sha256(
        json.dumps([e.model_dump() for e in entries], sort_keys=True).encode("utf-8")
    ).hexdigest()
    return SanctionsSnapshot(source=source, entry_count=len(entries), snapshot_sha256=digest, entries=entries)


def match_sanctions_name(query_name: str, snapshot: SanctionsSnapshot) -> list[SanctionsEntry]:
    """Deterministic case-insensitive exact/alias match (use fuzzy/phonetic matching in prod)."""
    needle = " ".join((query_name or "").lower().split())
    if not needle:
        return []
    hits: list[SanctionsEntry] = []
    for entry in snapshot.entries:
        candidates = [entry.name, *entry.aliases]
        if any(" ".join(c.lower().split()) == needle for c in candidates):
            hits.append(entry)
    return hits
