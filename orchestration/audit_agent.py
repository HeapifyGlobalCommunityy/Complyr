"""Local Audit Agent for immutable workflow evidence manifests."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .contracts import utcnow

_REMEDIATION_SECTIONS = (
    "policy_redlines",
    "control_specifications",
    "tickets",
    "test_cases",
    "vendor_items",
)


class AuditAgent:
    version = "orchestration.audit/1.0"

    def __init__(self, vault: Any | None = None):
        self.vault = vault

    def build_evidence_manifest(self, state: dict[str, Any]) -> dict[str, Any]:
        tenant_id = state["tenant_id"]
        workflow_id = state["workflow_id"]
        history = state.get("audit", [])
        persisted_events = (
            self.vault.get_events(tenant_id=tenant_id, workflow_id=workflow_id)
            if self.vault is not None
            else []
        )
        artifacts = self._artifact_refs(state, persisted_events=persisted_events)
        unstored_sections = self._unstored_remediation_sections(state)

        canonical = {
            "schema_version": state.get("schema_version"),
            "workflow_id": workflow_id,
            "tenant_id": tenant_id,
            "history": history,
            "artifact_refs": artifacts,
            "approval": state.get("approval"),
            "status": state.get("status"),
        }
        digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, default=str).encode()).hexdigest()

        manifest: dict[str, Any] = {
            "evidence_pack_ref": f"audit://{tenant_id}/{workflow_id}/{digest}",
            "manifest_hash": digest,
            "artifact_refs": artifacts,
            "event_count": len(history),
            "generated_at": utcnow(),
            "agent_version": self.version,
            "persisted": False,
            "unstored_remediation_sections": unstored_sections,
        }

        if self.vault is not None:
            latest_event = persisted_events[-1] if persisted_events else None
            if (
                latest_event is not None
                and latest_event.get("event_type") == "audit.manifest_generated"
                and (latest_event.get("payload") or {}).get("manifest_hash") == digest
            ):
                find_pack = getattr(self.vault, "get_evidence_pack_by_manifest_hash", None)
                existing_pack = (
                    find_pack(tenant_id=tenant_id, workflow_id=workflow_id, manifest_hash=digest)
                    if callable(find_pack)
                    else None
                )
                if existing_pack is not None:
                    manifest["evidence_pack_ref"] = existing_pack["evidence_pack_ref"]
                    manifest["pack_id"] = existing_pack["pack_id"]
                    manifest["persisted"] = True
                    return manifest

            approval = state.get("approval") or {}
            entry = self.vault.record_event(
                tenant_id=tenant_id,
                workflow_id=workflow_id,
                event_type="audit.manifest_generated",
                subject_type="workflow",
                subject_id=workflow_id,
                actor_id=approval.get("reviewer_id"),
                actor_role=approval.get("reviewer_role"),
                payload={
                    "manifest_hash": digest,
                    "event_count": len(history),
                    "artifact_refs": artifacts,
                    "status": state.get("status"),
                },
            )
            pack = self.vault.create_evidence_pack(
                tenant_id=tenant_id,
                workflow_id=workflow_id,
                manifest=manifest,
                canonical_payload=canonical,
                export_metadata={
                    "trigger_entry_id": entry["entry_id"],
                    "unstored_remediation_sections": unstored_sections,
                },
            )
            manifest["evidence_pack_ref"] = pack["evidence_pack_ref"]
            manifest["pack_id"] = pack["pack_id"]
            manifest["persisted"] = True

        return manifest

    @staticmethod
    def _artifact_refs(
        state: dict[str, Any],
        *,
        persisted_events: list[dict[str, Any]] | None = None,
    ) -> list[str]:
        refs: set[str] = set()
        event = state.get("verified_change_event", {})
        if event.get("artifact_ref"):
            refs.add(event["artifact_ref"])
        for section_key in ("verification", "remediation", "closure"):
            section = state.get(section_key) or {}
            if isinstance(section, dict) and section.get("artifact_ref"):
                refs.add(section["artifact_ref"])
        for entry in persisted_events or ():
            if entry.get("artifact_ref"):
                refs.add(entry["artifact_ref"])
        return sorted(refs)

    @staticmethod
    def _unstored_remediation_sections(state: dict[str, Any]) -> list[str]:
        remediation = state.get("remediation") or {}
        if not isinstance(remediation, dict):
            return []
        return [key for key in _REMEDIATION_SECTIONS if remediation.get(key)]
