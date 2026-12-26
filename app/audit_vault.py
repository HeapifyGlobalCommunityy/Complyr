"""Persistent, append-only, SHA-256 hash-chained Audit Evidence Vault."""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import asc, desc, select, text
from sqlalchemy.exc import IntegrityError

from app.models import AuditEvidenceEntry, AuditEvidencePack

GENESIS_HASH = "0" * 64
_MAX_SEQ_RETRIES = 5


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def canonical_json(data: Any) -> str:
    """Serialize data into deterministic canonical JSON for SHA-256 hashing."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def sha256_hex(raw: str | bytes) -> str:
    payload = raw.encode("utf-8") if isinstance(raw, str) else raw
    return hashlib.sha256(payload).hexdigest()


def compute_entry_hash(
    *,
    entry_id: str,
    tenant_id: str,
    workflow_id: str,
    sequence_no: int,
    event_type: str,
    subject_type: str | None,
    subject_id: str | None,
    actor_id: str | None,
    actor_role: str | None,
    payload_sha256: str,
    prev_entry_hash: str,
    artifact_ref: str | None,
    artifact_sha256: str | None,
    recorded_at: datetime,
) -> str:
    """Compute the SHA-256 hash chaining this entry to the previous entry and UTC timestamp."""
    canonical = {
        "entry_id": entry_id,
        "tenant_id": tenant_id,
        "workflow_id": workflow_id,
        "sequence_no": sequence_no,
        "event_type": event_type,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "payload_sha256": payload_sha256,
        "prev_entry_hash": prev_entry_hash,
        "artifact_ref": artifact_ref,
        "artifact_sha256": artifact_sha256,
        "recorded_at": _normalize_utc(recorded_at).isoformat(),
    }
    return sha256_hex(canonical_json(canonical))


def _compute_manifest_hash(canonical_payload: dict[str, Any]) -> str:
    """Compute SHA-256 manifest hash compatible with AuditAgent."""
    return sha256_hex(json.dumps(canonical_payload, sort_keys=True, default=str))


def _compute_pack_integrity_hash(
    *,
    pack_id: str,
    tenant_id: str,
    workflow_id: str,
    evidence_pack_ref: str,
    manifest_hash: str,
    manifest_json: dict[str, Any],
    artifact_refs: list[Any],
    event_count: int,
    agent_version: str,
    export_metadata: dict[str, Any] | None,
    created_at: datetime,
) -> str:
    protected_metadata = {
        k: v for k, v in (export_metadata or {}).items() if k != "pack_integrity_sha256"
    }
    canonical = {
        "pack_id": pack_id,
        "tenant_id": tenant_id,
        "workflow_id": workflow_id,
        "evidence_pack_ref": evidence_pack_ref,
        "manifest_hash": manifest_hash,
        "manifest_json": manifest_json,
        "artifact_refs": artifact_refs,
        "event_count": event_count,
        "agent_version": agent_version,
        "export_metadata": protected_metadata,
        "created_at": _normalize_utc(created_at).isoformat(),
    }
    return sha256_hex(canonical_json(canonical))


def _validate_tenant_and_workflow(tenant_id: str, workflow_id: str | None = None) -> None:
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id must be a non-empty string")
    if workflow_id is not None and (not isinstance(workflow_id, str) or not workflow_id.strip()):
        raise ValueError("workflow_id must be a non-empty string")


def _acquire_pg_advisory_lock(session: Any, tenant_id: str, workflow_id: str) -> None:
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        from app.db import set_tenant_context

        set_tenant_context(session, tenant_id)
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(CAST(:tid AS text)), hashtext(CAST(:wid AS text)))"),
            {"tid": tenant_id, "wid": workflow_id},
        )


def _is_sequence_conflict(exc: IntegrityError) -> bool:
    msg = f"{exc} {getattr(exc, 'orig', '')}".lower()
    return (
        "uq_audit_evidence_tenant_wf_seq" in msg
        or ("unique" in msg and "sequence_no" in msg)
    )


def _entry_to_dict(row: AuditEvidenceEntry) -> dict[str, Any]:
    return {
        "entry_id": row.entry_id,
        "tenant_id": row.tenant_id,
        "workflow_id": row.workflow_id,
        "sequence_no": row.sequence_no,
        "event_type": row.event_type,
        "subject_type": row.subject_type,
        "subject_id": row.subject_id,
        "actor_id": row.actor_id,
        "actor_role": row.actor_role,
        "payload": row.payload_json,
        "payload_sha256": row.payload_sha256,
        "prev_entry_hash": row.prev_entry_hash,
        "entry_hash": row.entry_hash,
        "artifact_ref": row.artifact_ref,
        "artifact_sha256": row.artifact_sha256,
        "recorded_at": _normalize_utc(row.recorded_at).isoformat(),
    }


def _pack_to_dict(row: AuditEvidencePack) -> dict[str, Any]:
    return {
        "pack_id": row.pack_id,
        "tenant_id": row.tenant_id,
        "workflow_id": row.workflow_id,
        "evidence_pack_ref": row.evidence_pack_ref,
        "manifest_hash": row.manifest_hash,
        "manifest": row.manifest_json,
        "artifact_refs": row.artifact_refs,
        "event_count": row.event_count,
        "agent_version": row.agent_version,
        "export_metadata": row.export_metadata or {},
        "created_at": _normalize_utc(row.created_at).isoformat(),
    }


class AuditVaultService:
    """Append-only PostgreSQL Audit Evidence Vault with SHA-256 hash chaining."""

    def __init__(self, session_factory: Callable[[], Any] | None = None):
        self._session_factory = session_factory
        self._write_lock = threading.Lock()

    def _get_session_factory(self) -> Callable[[], Any]:
        if self._session_factory is not None:
            return self._session_factory
        from app.db import SessionLocal

        return SessionLocal

    def record_event(
        self,
        *,
        tenant_id: str,
        workflow_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        subject_type: str | None = None,
        subject_id: str | None = None,
        actor_id: str | None = None,
        actor_role: str | None = None,
        artifact_ref: str | None = None,
        artifact_sha256: str | None = None,
    ) -> dict[str, Any]:
        """Append a tamper-evident, hash-chained audit event."""
        _validate_tenant_and_workflow(tenant_id, workflow_id)
        if not event_type or not str(event_type).strip():
            raise ValueError("event_type must be a non-empty string")

        normalized_payload = json.loads(canonical_json(payload if payload is not None else {}))
        session_factory = self._get_session_factory()

        for attempt in range(_MAX_SEQ_RETRIES):
            with self._write_lock:
                with session_factory() as session:
                    from app.db import set_tenant_context

                    set_tenant_context(session, tenant_id)
                    try:
                        result_dict = self.record_event_in_session(
                            session, tenant_id=tenant_id, workflow_id=workflow_id,
                            event_type=event_type, payload=normalized_payload,
                            subject_type=subject_type, subject_id=subject_id,
                            actor_id=actor_id, actor_role=actor_role,
                            artifact_ref=artifact_ref, artifact_sha256=artifact_sha256,
                            flush_pending=False,
                        )
                        session.commit()
                        return result_dict
                    except IntegrityError as exc:
                        session.rollback()
                        if not _is_sequence_conflict(exc) or attempt == _MAX_SEQ_RETRIES - 1:
                            raise

        raise RuntimeError("Failed to append audit evidence entry after retries")

    def record_event_in_session(
        self, session: Any, *, tenant_id: str, workflow_id: str, event_type: str,
        payload: dict[str, Any] | None = None, subject_type: str | None = None,
        subject_id: str | None = None, actor_id: str | None = None,
        actor_role: str | None = None, artifact_ref: str | None = None,
        artifact_sha256: str | None = None,
        flush_pending: bool = True,
    ) -> dict[str, Any]:
        """Append within a caller-owned transaction; never commits or rolls it back.

        PostgreSQL serializes the workflow chain until the surrounding transaction
        ends. Callers must roll back their full operation on any failure.
        """
        _validate_tenant_and_workflow(tenant_id, workflow_id)
        if not event_type or not str(event_type).strip():
            raise ValueError("event_type must be a non-empty string")
        normalized = json.loads(canonical_json(payload if payload is not None else {}))
        payload_hash = sha256_hex(canonical_json(normalized))
        _acquire_pg_advisory_lock(session, tenant_id, workflow_id)
        # Earlier entries in this same batch must be visible even with autoflush=False.
        if flush_pending:
            session.flush()
        latest = session.scalar(select(AuditEvidenceEntry).where(
            AuditEvidenceEntry.tenant_id == tenant_id, AuditEvidenceEntry.workflow_id == workflow_id,
        ).order_by(desc(AuditEvidenceEntry.sequence_no)).limit(1))
        sequence = 1 if latest is None else latest.sequence_no + 1
        previous = GENESIS_HASH if latest is None else latest.entry_hash
        entry_id, at = f"AEV-{uuid.uuid4().hex[:16].upper()}", _utcnow()
        entry_hash = compute_entry_hash(
            entry_id=entry_id, tenant_id=tenant_id, workflow_id=workflow_id,
            sequence_no=sequence, event_type=event_type, subject_type=subject_type,
            subject_id=subject_id, actor_id=actor_id, actor_role=actor_role,
            payload_sha256=payload_hash, prev_entry_hash=previous,
            artifact_ref=artifact_ref, artifact_sha256=artifact_sha256, recorded_at=at,
        )
        entry = AuditEvidenceEntry(
            entry_id=entry_id, tenant_id=tenant_id, workflow_id=workflow_id,
            sequence_no=sequence, event_type=event_type, subject_type=subject_type,
            subject_id=subject_id, actor_id=actor_id, actor_role=actor_role,
            payload_json=normalized, payload_sha256=payload_hash, prev_entry_hash=previous,
            entry_hash=entry_hash, artifact_ref=artifact_ref,
            artifact_sha256=artifact_sha256, recorded_at=at,
        )
        session.add(entry)
        if flush_pending:
            session.flush()
        return _entry_to_dict(entry)

    def get_events(
        self,
        *,
        tenant_id: str,
        workflow_id: str | None = None,
        event_type: str | None = None,
        subject_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve tenant-scoped audit events ordered by workflow and sequence number."""
        _validate_tenant_and_workflow(tenant_id, workflow_id)
        session_factory = self._get_session_factory()
        with session_factory() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            stmt = select(AuditEvidenceEntry).where(AuditEvidenceEntry.tenant_id == tenant_id)
            if workflow_id is not None:
                stmt = stmt.where(AuditEvidenceEntry.workflow_id == workflow_id)
            if event_type is not None:
                stmt = stmt.where(AuditEvidenceEntry.event_type == event_type)
            if subject_id is not None:
                stmt = stmt.where(AuditEvidenceEntry.subject_id == subject_id)
            stmt = stmt.order_by(
                asc(AuditEvidenceEntry.workflow_id),
                asc(AuditEvidenceEntry.sequence_no),
            )
            rows = session.scalars(stmt).all()
            return [_entry_to_dict(row) for row in rows]

    def _verify_chain_in_session(
        self,
        session: Any,
        *,
        tenant_id: str,
        workflow_id: str | None = None,
        expected_head_hash: str | None = None,
        expected_min_events: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, list[AuditEvidenceEntry]]]:
        entry_stmt = select(AuditEvidenceEntry).where(AuditEvidenceEntry.tenant_id == tenant_id)
        pack_stmt = select(AuditEvidencePack).where(AuditEvidencePack.tenant_id == tenant_id)
        if workflow_id is not None:
            entry_stmt = entry_stmt.where(AuditEvidenceEntry.workflow_id == workflow_id)
            pack_stmt = pack_stmt.where(AuditEvidencePack.workflow_id == workflow_id)
        entry_stmt = entry_stmt.order_by(
            asc(AuditEvidenceEntry.workflow_id),
            asc(AuditEvidenceEntry.sequence_no),
        )
        rows = session.scalars(entry_stmt).all()
        packs = session.scalars(pack_stmt).all()

        errors: list[dict[str, Any]] = []
        workflows: dict[str, list[AuditEvidenceEntry]] = {}
        for row in rows:
            workflows.setdefault(row.workflow_id, []).append(row)

        packs_by_wf: dict[str, list[AuditEvidencePack]] = {}
        for pack in packs:
            packs_by_wf.setdefault(pack.workflow_id, []).append(pack)
            workflows.setdefault(pack.workflow_id, [])

        if workflow_id is not None and (expected_head_hash is not None or expected_min_events is not None):
            workflows.setdefault(workflow_id, [])

        head_hashes: dict[str, str] = {}
        event_counts: dict[str, int] = {}

        for wf_id, entries in workflows.items():
            expected_seq = 1
            expected_prev = GENESIS_HASH
            seq_to_hash: dict[int, str] = {}

            for row in entries:
                if row.sequence_no != expected_seq:
                    errors.append({
                        "workflow_id": wf_id,
                        "entry_id": row.entry_id,
                        "issue": "SEQUENCE_GAP_OR_MISMATCH",
                        "expected": expected_seq,
                        "actual": row.sequence_no,
                    })

                if row.prev_entry_hash != expected_prev:
                    errors.append({
                        "workflow_id": wf_id,
                        "entry_id": row.entry_id,
                        "sequence_no": row.sequence_no,
                        "issue": "PREV_HASH_MISMATCH",
                        "expected": expected_prev,
                        "actual": row.prev_entry_hash,
                    })

                actual_payload_hash = sha256_hex(canonical_json(row.payload_json))
                if actual_payload_hash != row.payload_sha256:
                    errors.append({
                        "workflow_id": wf_id,
                        "entry_id": row.entry_id,
                        "sequence_no": row.sequence_no,
                        "issue": "PAYLOAD_HASH_MISMATCH",
                        "expected": row.payload_sha256,
                        "actual": actual_payload_hash,
                    })

                expected_entry_hash = compute_entry_hash(
                    entry_id=row.entry_id,
                    tenant_id=row.tenant_id,
                    workflow_id=row.workflow_id,
                    sequence_no=row.sequence_no,
                    event_type=row.event_type,
                    subject_type=row.subject_type,
                    subject_id=row.subject_id,
                    actor_id=row.actor_id,
                    actor_role=row.actor_role,
                    payload_sha256=row.payload_sha256,
                    prev_entry_hash=row.prev_entry_hash,
                    artifact_ref=row.artifact_ref,
                    artifact_sha256=row.artifact_sha256,
                    recorded_at=row.recorded_at,
                )
                if expected_entry_hash != row.entry_hash:
                    errors.append({
                        "workflow_id": wf_id,
                        "entry_id": row.entry_id,
                        "sequence_no": row.sequence_no,
                        "issue": "ENTRY_HASH_MISMATCH",
                        "expected": expected_entry_hash,
                        "actual": row.entry_hash,
                    })

                seq_to_hash[row.sequence_no] = row.entry_hash
                expected_seq = row.sequence_no + 1
                expected_prev = row.entry_hash

            if entries:
                head_hashes[wf_id] = entries[-1].entry_hash
            event_counts[wf_id] = len(entries)

            # Verify against any persisted pack anchors for this workflow
            for pack in packs_by_wf.get(wf_id, ()):
                meta = pack.export_metadata or {}
                anchored_head = meta.get("chain_head_hash")
                anchored_count = meta.get("chain_event_count")
                if anchored_count is not None and len(entries) < int(anchored_count):
                    errors.append({
                        "workflow_id": wf_id,
                        "pack_id": pack.pack_id,
                        "issue": "CHAIN_TRUNCATED",
                        "expected_min_events": int(anchored_count),
                        "actual_events": len(entries),
                    })
                if anchored_head is not None:
                    if anchored_count is not None:
                        actual_at_anchor = seq_to_hash.get(int(anchored_count))
                        if actual_at_anchor != anchored_head:
                            errors.append({
                                "workflow_id": wf_id,
                                "pack_id": pack.pack_id,
                                "issue": "ANCHORED_HEAD_MISSING",
                                "expected": anchored_head,
                                "actual": actual_at_anchor,
                            })
                    elif anchored_head not in set(seq_to_hash.values()):
                        errors.append({
                            "workflow_id": wf_id,
                            "pack_id": pack.pack_id,
                            "issue": "ANCHORED_HEAD_MISSING",
                            "expected": anchored_head,
                        })

            # Verify caller-supplied anchor expectations when provided
            if expected_min_events is not None and len(entries) < expected_min_events:
                errors.append({
                    "workflow_id": wf_id,
                    "issue": "CHAIN_TRUNCATED",
                    "expected_min_events": expected_min_events,
                    "actual_events": len(entries),
                })
            if expected_head_hash is not None and expected_head_hash != GENESIS_HASH:
                if expected_head_hash not in set(seq_to_hash.values()):
                    errors.append({
                        "workflow_id": wf_id,
                        "issue": "EXPECTED_HEAD_NOT_FOUND",
                        "expected": expected_head_hash,
                        "actual": head_hashes.get(wf_id),
                    })

        result = {
            "valid": len(errors) == 0,
            "tenant_id": tenant_id,
            "workflow_id": workflow_id,
            "workflows_checked": len(workflows),
            "checked_entries": len(rows),
            "head_hashes": head_hashes,
            "event_counts": event_counts,
            "errors": errors,
        }
        return result, workflows

    def verify_chain(
        self,
        *,
        tenant_id: str,
        workflow_id: str | None = None,
        expected_head_hash: str | None = None,
        expected_min_events: int | None = None,
    ) -> dict[str, Any]:
        """Verify SHA-256 payload hashes, sequence continuity, and anchored chain heads."""
        _validate_tenant_and_workflow(tenant_id, workflow_id)
        if expected_head_hash is not None and workflow_id is None:
            raise ValueError("workflow_id is required when expected_head_hash is specified")
        if expected_min_events is not None and workflow_id is None:
            raise ValueError("workflow_id is required when expected_min_events is specified")

        session_factory = self._get_session_factory()
        with session_factory() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            result, _ = self._verify_chain_in_session(
                session,
                tenant_id=tenant_id,
                workflow_id=workflow_id,
                expected_head_hash=expected_head_hash,
                expected_min_events=expected_min_events,
            )
            return result

    def create_evidence_pack(
        self,
        *,
        tenant_id: str,
        workflow_id: str,
        manifest: dict[str, Any] | None = None,
        canonical_payload: dict[str, Any] | None = None,
        export_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Verify the chain, snapshot its events, and persist an AuditEvidencePack in one transaction."""
        _validate_tenant_and_workflow(tenant_id, workflow_id)
        session_factory = self._get_session_factory()

        with self._write_lock:
            with session_factory() as session:
                from app.db import set_tenant_context

                set_tenant_context(session, tenant_id)
                _acquire_pg_advisory_lock(session, tenant_id, workflow_id)

                chain_status, workflows = self._verify_chain_in_session(
                    session, tenant_id=tenant_id, workflow_id=workflow_id
                )
                if not chain_status["valid"]:
                    raise ValueError(
                        f"Cannot create evidence pack for corrupted audit chain: {chain_status['errors']}"
                    )

                entries = workflows.get(workflow_id, [])
                vault_events = [_entry_to_dict(e) for e in entries]
                chain_head_hash = entries[-1].entry_hash if entries else None
                chain_event_count = len(entries)

                if manifest is None:
                    persisted_refs = sorted(
                        {e["artifact_ref"] for e in vault_events if e.get("artifact_ref")}
                    )
                    canonical_body = {
                        "tenant_id": tenant_id,
                        "workflow_id": workflow_id,
                        "events": [
                            {
                                "entry_id": e["entry_id"],
                                "sequence_no": e["sequence_no"],
                                "event_type": e["event_type"],
                                "entry_hash": e["entry_hash"],
                            }
                            for e in vault_events
                        ],
                        "artifact_refs": persisted_refs,
                    }
                    manifest_hash = _compute_manifest_hash(canonical_body)
                    stored_manifest = {
                        "tenant_id": tenant_id,
                        "workflow_id": workflow_id,
                        "artifact_refs": persisted_refs,
                        "event_count": chain_event_count,
                        "agent_version": "orchestration.audit/1.0",
                        "canonical_payload": canonical_body,
                    }
                else:
                    raw_manifest = json.loads(canonical_json(manifest))
                    if "tenant_id" in raw_manifest and raw_manifest["tenant_id"] != tenant_id:
                        raise ValueError("manifest tenant_id does not match tenant_id")
                    if "workflow_id" in raw_manifest and raw_manifest["workflow_id"] != workflow_id:
                        raise ValueError("manifest workflow_id does not match workflow_id")

                    if canonical_payload is not None:
                        norm_canonical = json.loads(canonical_json(canonical_payload))
                    elif "canonical_payload" in raw_manifest:
                        norm_canonical = raw_manifest["canonical_payload"]
                    elif "manifest_hash" in raw_manifest:
                        raise ValueError(
                            "External manifest_hash cannot be verified without canonical_payload"
                        )
                    else:
                        norm_canonical = raw_manifest

                    if not isinstance(norm_canonical, dict):
                        raise ValueError("canonical_payload must be a JSON object")
                    if "tenant_id" in norm_canonical and norm_canonical["tenant_id"] != tenant_id:
                        raise ValueError("canonical_payload tenant_id does not match tenant_id")
                    if "workflow_id" in norm_canonical and norm_canonical["workflow_id"] != workflow_id:
                        raise ValueError("canonical_payload workflow_id does not match workflow_id")

                    manifest_hash = _compute_manifest_hash(norm_canonical)
                    if (
                        "manifest_hash" in raw_manifest
                        and str(raw_manifest["manifest_hash"]) != manifest_hash
                    ):
                        raise ValueError(
                            "Provided manifest_hash does not match canonical_payload"
                        )

                    stored_manifest = {**raw_manifest, "canonical_payload": norm_canonical}

                pack_id = f"PACK-{uuid.uuid4().hex[:16].upper()}"
                evidence_pack_ref = f"vault://packs/{tenant_id}/{pack_id}"
                artifact_refs = list(stored_manifest.get("artifact_refs") or [])
                agent_version = str(stored_manifest.get("agent_version") or "orchestration.audit/1.0")
                created_at = _utcnow()

                metadata = json.loads(canonical_json(export_metadata or {}))
                metadata.pop("pack_integrity_sha256", None)
                metadata.update({
                    "hash_algorithm": "sha256",
                    "chain_verified_at_creation": True,
                    "chain_head_hash": chain_head_hash,
                    "chain_event_count": chain_event_count,
                })

                integrity_sha256 = _compute_pack_integrity_hash(
                    pack_id=pack_id,
                    tenant_id=tenant_id,
                    workflow_id=workflow_id,
                    evidence_pack_ref=evidence_pack_ref,
                    manifest_hash=manifest_hash,
                    manifest_json=stored_manifest,
                    artifact_refs=artifact_refs,
                    event_count=chain_event_count,
                    agent_version=agent_version,
                    export_metadata=metadata,
                    created_at=created_at,
                )
                metadata["pack_integrity_sha256"] = integrity_sha256

                pack = AuditEvidencePack(
                    pack_id=pack_id,
                    tenant_id=tenant_id,
                    workflow_id=workflow_id,
                    evidence_pack_ref=evidence_pack_ref,
                    manifest_hash=manifest_hash,
                    manifest_json=stored_manifest,
                    artifact_refs=artifact_refs,
                    event_count=chain_event_count,
                    agent_version=agent_version,
                    export_metadata=metadata,
                    created_at=created_at,
                )
                result_dict = _pack_to_dict(pack)
                session.add(pack)
                session.commit()
                return result_dict

    def get_evidence_pack(self, pack_id: str, *, tenant_id: str) -> dict[str, Any] | None:
        """Retrieve a stored evidence pack strictly scoped to tenant_id."""
        _validate_tenant_and_workflow(tenant_id)
        session_factory = self._get_session_factory()
        with session_factory() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            pack = session.scalar(
                select(AuditEvidencePack).where(
                    AuditEvidencePack.pack_id == pack_id,
                    AuditEvidencePack.tenant_id == tenant_id,
                )
            )
            if pack is None:
                return None
            return _pack_to_dict(pack)

    def get_evidence_pack_by_manifest_hash(
        self,
        *,
        tenant_id: str,
        workflow_id: str,
        manifest_hash: str,
    ) -> dict[str, Any] | None:
        """Retrieve the latest tenant- and workflow-scoped pack matching manifest_hash."""
        _validate_tenant_and_workflow(tenant_id, workflow_id)
        session_factory = self._get_session_factory()
        with session_factory() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            pack = session.scalar(
                select(AuditEvidencePack)
                .where(
                    AuditEvidencePack.tenant_id == tenant_id,
                    AuditEvidencePack.workflow_id == workflow_id,
                    AuditEvidencePack.manifest_hash == manifest_hash,
                )
                .order_by(desc(AuditEvidencePack.created_at))
                .limit(1)
            )
            if pack is None:
                return None
            return _pack_to_dict(pack)

    def verify_pack(self, pack_id: str, *, tenant_id: str) -> dict[str, Any]:
        """Verify stored pack manifest hash, metadata integrity, and anchored chain head."""
        _validate_tenant_and_workflow(tenant_id)
        session_factory = self._get_session_factory()
        with session_factory() as session:
            from app.db import set_tenant_context

            set_tenant_context(session, tenant_id)
            pack = session.scalar(
                select(AuditEvidencePack).where(
                    AuditEvidencePack.pack_id == pack_id,
                    AuditEvidencePack.tenant_id == tenant_id,
                )
            )
            if pack is None:
                return {
                    "valid": False,
                    "pack_id": pack_id,
                    "tenant_id": tenant_id,
                    "errors": [{"issue": "PACK_NOT_FOUND"}],
                }

            errors: list[dict[str, Any]] = []
            manifest_json = pack.manifest_json or {}
            metadata = pack.export_metadata or {}

            if "tenant_id" in manifest_json and manifest_json["tenant_id"] != pack.tenant_id:
                errors.append({
                    "issue": "MANIFEST_TENANT_MISMATCH",
                    "expected": pack.tenant_id,
                    "actual": manifest_json["tenant_id"],
                })
            if "workflow_id" in manifest_json and manifest_json["workflow_id"] != pack.workflow_id:
                errors.append({
                    "issue": "MANIFEST_WORKFLOW_MISMATCH",
                    "expected": pack.workflow_id,
                    "actual": manifest_json["workflow_id"],
                })

            canonical_payload = manifest_json.get("canonical_payload")
            if not isinstance(canonical_payload, dict):
                errors.append({"issue": "MISSING_CANONICAL_PAYLOAD"})
            else:
                if "tenant_id" in canonical_payload and canonical_payload["tenant_id"] != pack.tenant_id:
                    errors.append({
                        "issue": "CANONICAL_TENANT_MISMATCH",
                        "expected": pack.tenant_id,
                        "actual": canonical_payload["tenant_id"],
                    })
                if "workflow_id" in canonical_payload and canonical_payload["workflow_id"] != pack.workflow_id:
                    errors.append({
                        "issue": "CANONICAL_WORKFLOW_MISMATCH",
                        "expected": pack.workflow_id,
                        "actual": canonical_payload["workflow_id"],
                    })
                recomputed_manifest_hash = _compute_manifest_hash(canonical_payload)
                if recomputed_manifest_hash != pack.manifest_hash:
                    errors.append({
                        "issue": "MANIFEST_HASH_MISMATCH",
                        "expected": pack.manifest_hash,
                        "actual": recomputed_manifest_hash,
                    })

            if "manifest_hash" in manifest_json and manifest_json["manifest_hash"] != pack.manifest_hash:
                errors.append({
                    "issue": "EMBEDDED_MANIFEST_HASH_MISMATCH",
                    "expected": pack.manifest_hash,
                    "actual": manifest_json["manifest_hash"],
                })

            expected_integrity = _compute_pack_integrity_hash(
                pack_id=pack.pack_id,
                tenant_id=pack.tenant_id,
                workflow_id=pack.workflow_id,
                evidence_pack_ref=pack.evidence_pack_ref,
                manifest_hash=pack.manifest_hash,
                manifest_json=manifest_json,
                artifact_refs=pack.artifact_refs or [],
                event_count=pack.event_count,
                agent_version=pack.agent_version,
                export_metadata=metadata,
                created_at=pack.created_at,
            )
            stored_integrity = metadata.get("pack_integrity_sha256")
            if stored_integrity != expected_integrity:
                errors.append({
                    "issue": "PACK_INTEGRITY_HASH_MISMATCH",
                    "expected": stored_integrity,
                    "actual": expected_integrity,
                })

            chain_result, workflows = self._verify_chain_in_session(
                session, tenant_id=pack.tenant_id, workflow_id=pack.workflow_id
            )
            if not chain_result["valid"]:
                errors.append({
                    "issue": "CHAIN_VERIFICATION_FAILED",
                    "chain_errors": chain_result["errors"],
                })

            # Explicit chain-head and event-count anchor check against snapshot
            wf_entries = workflows.get(pack.workflow_id, [])
            anchored_count = int(metadata.get("chain_event_count", pack.event_count))
            anchored_head = metadata.get("chain_head_hash")

            if len(wf_entries) < anchored_count:
                errors.append({
                    "issue": "CHAIN_TRUNCATED",
                    "expected_min_events": anchored_count,
                    "actual_events": len(wf_entries),
                })
            if anchored_head is not None:
                seq_map = {e.sequence_no: e.entry_hash for e in wf_entries}
                if seq_map.get(anchored_count) != anchored_head:
                    errors.append({
                        "issue": "ANCHORED_HEAD_MISSING",
                        "expected": anchored_head,
                        "actual": seq_map.get(anchored_count),
                    })

            return {
                "valid": len(errors) == 0,
                "pack_id": pack.pack_id,
                "tenant_id": pack.tenant_id,
                "workflow_id": pack.workflow_id,
                "manifest_hash": pack.manifest_hash,
                "chain_valid": chain_result["valid"],
                "errors": errors,
            }


_default_vault = AuditVaultService()


def record_event(**kwargs: Any) -> dict[str, Any]:
    return _default_vault.record_event(**kwargs)


def get_events(**kwargs: Any) -> list[dict[str, Any]]:
    return _default_vault.get_events(**kwargs)


def verify_chain(**kwargs: Any) -> dict[str, Any]:
    return _default_vault.verify_chain(**kwargs)


def create_evidence_pack(**kwargs: Any) -> dict[str, Any]:
    return _default_vault.create_evidence_pack(**kwargs)


def get_evidence_pack(pack_id: str, *, tenant_id: str) -> dict[str, Any] | None:
    return _default_vault.get_evidence_pack(pack_id, tenant_id=tenant_id)


def verify_pack(pack_id: str, *, tenant_id: str) -> dict[str, Any]:
    return _default_vault.verify_pack(pack_id, tenant_id=tenant_id)
