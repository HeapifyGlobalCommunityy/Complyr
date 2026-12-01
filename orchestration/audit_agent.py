"""Local Audit Agent for immutable workflow evidence manifests."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .contracts import utcnow


class AuditAgent:
    version = "orchestration.audit/1.0"

    def build_evidence_manifest(self, state: dict[str, Any]) -> dict[str, Any]:
        tenant_id = state["tenant_id"]
        workflow_id = state["workflow_id"]
        history = state.get("audit", [])
        artifacts = self._artifact_refs(state)
        canonical = {"schema_version": state.get("schema_version"), "workflow_id": workflow_id,
                     "tenant_id": tenant_id, "history": history, "artifact_refs": artifacts,
                     "approval": state.get("approval"), "status": state.get("status")}
        digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, default=str).encode()).hexdigest()
        return {"evidence_pack_ref": f"audit://{tenant_id}/{workflow_id}/{digest}",
                "manifest_hash": digest, "artifact_refs": artifacts,
                "event_count": len(history), "generated_at": utcnow(),
                "agent_version": self.version}

    @staticmethod
    def _artifact_refs(state: dict[str, Any]) -> list[str]:
        refs = set()
        event = state.get("verified_change_event", {})
        if event.get("artifact_ref"): refs.add(event["artifact_ref"])
        remediation = state.get("remediation", {})
        for key in ("policy_redlines", "control_specifications", "tickets", "test_cases", "vendor_items"):
            if remediation.get(key): refs.add(f"workflow://{state['workflow_id']}/remediation/{key}")
        return sorted(refs)
