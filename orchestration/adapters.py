from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Callable, TypeVar

from .contracts import ApplicabilityDecision, VerificationDecision, utcnow
from .audit_agent import AuditAgent


class AdapterError(RuntimeError): pass
class AgentUnavailable(AdapterError): pass
class InvalidAgentOutput(AdapterError): pass


T = TypeVar("T")


def run_with_retry(
    fn: Callable[[], T],
    *,
    max_attempts: int = 2,
    backoff_seconds: float = 0.25,
    retryable: tuple[type[Exception], ...] = (AgentUnavailable,),
) -> T:
    """Retry transient adapter calls with short exponential backoff."""
    last_exc: Exception | None = None
    for attempt in range(1, max(1, max_attempts) + 1):
        try:
            return fn()
        except retryable as exc:
            last_exc = exc
            if attempt >= max_attempts:
                raise
            time.sleep(backoff_seconds * attempt)
    assert last_exc is not None
    raise last_exc


class IngestionAdapter:
    agent_version = "app.ingestion/main"

    def invoke(self, document: dict[str, Any]) -> dict[str, Any]:
        required = {"document_id", "version_id", "title", "content_hash", "artifact_ref"}
        if missing := required - document.keys():
            raise InvalidAgentOutput(f"missing ingestion fields: {sorted(missing)}")
        if not document.get("valid", True):
            raise InvalidAgentOutput("document failed extraction/quality validation")
        return {"document": document, "provenance": document.get("source_url"),
                "agent_version": self.agent_version, "processed_at": utcnow()}


class SemanticDiffAdapter:
    agent_version = "app.semantic_diff/main"

    def invoke(self, ingestion: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
        # Support pre-supplied changes (unit tests / offline payloads) as well as live Postgres diffing.
        doc = ingestion["document"]
        supplied = doc.get("semantic_changes")
        if previous is None and supplied is None:
            return {"changes": [], "review_required": True, "reason": "previous version missing",
                    "agent_version": self.agent_version}
        if supplied is not None:
            changes = supplied
        else:
            changes, review_required, job_id = self._run_live_diff(doc, previous or {})
            return {
                "job_id": job_id,
                "changes": changes,
                "review_required": review_required,
                "agent_version": self.agent_version,
            }

        for change in changes:
            if not change.get("new_text_span") or not change.get("citation"):
                raise InvalidAgentOutput("semantic change lacks exact text span or citation")
        return {"changes": changes, "review_required": any(c.get("requires_human_review", False) for c in changes),
                "agent_version": self.agent_version}

    def _run_live_diff(
        self, doc: dict[str, Any], previous: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], bool, int]:
        try:
            base_version_id = int(previous["version_id"])
            new_version_id = int(doc["version_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidAgentOutput(f"live semantic diff requires integer version_id values: {exc}") from exc

        try:
            from app.db import SessionLocal
            from app.semantic_diff.engine import ComparisonInputError, execute_semantic_diff
        except Exception as exc:
            raise AgentUnavailable(f"semantic diff engine unavailable: {exc}") from exc

        try:
            with SessionLocal() as session:
                job = execute_semantic_diff(session, base_version_id, new_version_id)
                doc_id = doc.get("document_id", "")
                changes = [
                    {
                        "id": item.id,
                        "change_category": item.change_category,
                        "modality_shift": item.modality_shift,
                        "clause_reference": item.clause_reference,
                        "title": item.title,
                        "summary": item.summary,
                        "base_text_span": item.base_text_span,
                        "base_page": item.base_page,
                        "new_text_span": item.new_text_span,
                        "new_page": item.new_page,
                        "citation": f"rbi:{doc_id}#v{new_version_id}:p{item.new_page}:{item.new_char_start}-{item.new_char_end}",
                        "confidence_score": item.confidence_score,
                        "requires_human_review": item.requires_human_review,
                    }
                    for item in job.items
                ]
                review_required = job.status == "REVIEW_REQUIRED" or any(
                    c["requires_human_review"] for c in changes
                )
                return changes, review_required, job.id
        except ComparisonInputError as exc:
            raise InvalidAgentOutput(f"invalid semantic diff scope: {exc}") from exc
        except Exception as exc:
            raise AgentUnavailable(f"semantic diff execution failed: {exc}") from exc


class ApplicabilityAdapter:
    agent_version = "ApplicabilityAgent"

    def invoke(self, profile: dict[str, Any], regulation: dict[str, Any]) -> dict[str, Any]:
        root = Path(__file__).resolve().parents[1] / "Applicability-Agent"
        if str(root) not in sys.path: sys.path.insert(0, str(root))
        try:
            from compli_core.agent3_applicability.engine import ApplicabilityAgent
            from compli_core.models.nbfc_profile import NBFCProfile
            from compli_core.models.regulation import RegulatoryDocument
            result = ApplicabilityAgent().assess_applicability(NBFCProfile(**profile), RegulatoryDocument(**regulation))
        except Exception as exc:
            raise AgentUnavailable(f"applicability invocation failed: {exc}") from exc
        data = result.model_dump(mode="json")
        data["decision"] = {"APPLICABLE": ApplicabilityDecision.APPLICABLE.value,
                            "NOT_APPLICABLE": ApplicabilityDecision.NOT_APPLICABLE.value,
                            "NEEDS_HUMAN_REVIEW": ApplicabilityDecision.UNKNOWN.value}[data["status"]]
        data["agent_version"] = self.agent_version
        return data


class ImpactAdapter:
    agent_version = "ImpactAgent"

    def invoke(self, applicability: dict[str, Any], profile: dict[str, Any], regulation: dict[str, Any]) -> dict[str, Any]:
        root = Path(__file__).resolve().parents[1] / "Applicability-Agent"
        if str(root) not in sys.path: sys.path.insert(0, str(root))
        try:
            from compli_core.agent4_impact.engine import ImpactAgent
            from compli_core.models.applicability import ApplicabilityResult
            from compli_core.models.nbfc_profile import NBFCProfile
            from compli_core.models.regulation import RegulatoryDocument
            result = ImpactAgent().assess_impact(ApplicabilityResult(**{k:v for k,v in applicability.items() if k not in {"decision","agent_version"}}),
                RegulatoryDocument(**regulation), NBFCProfile(**profile))
            return {**result.model_dump(mode="json"), "agent_version": self.agent_version}
        except Exception as exc:
            raise AgentUnavailable(f"impact invocation failed: {exc}") from exc


class VerifierAdapter:
    agent_version = "VerifierAgent/deterministic-contract"

    def verify_change(self, diff: dict[str, Any]) -> dict[str, Any]:
        changes = diff.get("changes", [])
        valid = bool(changes) and all(c.get("citation") and c.get("new_text_span") for c in changes)
        if diff.get("review_required"):
            decision = VerificationDecision.REVIEW_REQUIRED
        else:
            decision = VerificationDecision.VERIFIED if valid else VerificationDecision.FAILED_VERIFICATION
        return {"decision": decision.value, "citation_coverage": 1.0 if valid else 0.0,
                "agent_version": self.agent_version, "verified_at": utcnow()}

    def verify_impact(self, impact: dict[str, Any]) -> dict[str, Any]:
        impacts = impact.get("impacts", [])
        grounded = bool(impacts) and all(i.get("supporting_clause_text") and i.get("supporting_clause_id") for i in impacts)
        decision = VerificationDecision.REVIEW_REQUIRED if impact.get("human_review_required") else (
            VerificationDecision.VERIFIED if grounded else VerificationDecision.FAILED_VERIFICATION)
        return {"decision": decision.value, "citation_coverage": 1.0 if grounded else 0.0,
                "agent_version": self.agent_version, "verified_at": utcnow()}


class RemediationAdapter:
    agent_version = "team3.RemediationAgent"

    def invoke(
        self,
        impact: dict[str, Any],
        profile: dict[str, Any],
        event: dict[str, Any],
        feedback: str | None = None,
    ) -> dict[str, Any]:
        try:
            from team3_remediation.remediation_agent import RemediationAgent
            from team3_remediation.schemas import ImpactAssessmentInput
            first = impact["impacts"][0]
            gap_desc = first["explanation"]
            if feedback:
                gap_desc = f"{gap_desc}\n[Reviewer Revision Request]: {feedback}"
            payload = ImpactAssessmentInput(
                impact_id=first["impact_id"], regulation_source=impact["regulation_title"],
                clause_id=first["supporting_clause_id"], clause_text=first["supporting_clause_text"],
                citations=event.get("citations", [first["supporting_clause_id"]]), nbfc_layer=profile.get("layer") or "UNKNOWN",
                impacted_product=(profile.get("products_offered") or ["unspecified"])[0], impacted_journey="unspecified",
                impacted_components=[first["business_area"]], gap_description=gap_desc,
                risk_severity=first["severity"], verification_confidence=1.0)
            result = RemediationAgent().generate_remediation_plan(payload)
            if feedback:
                for ticket in result.tickets:
                    ticket.acceptance_criteria.append(f"Reviewer Revision: {feedback}")
            return {**result.model_dump(mode="json"), "agent_version": self.agent_version,
                    "implementation_status": "NOT_STARTED", "closure_verified": False}
        except Exception as exc:
            raise AgentUnavailable(f"remediation invocation failed: {exc}") from exc


class AuditAdapter:
    agent_version = AuditAgent.version

    def invoke(self, state: dict[str, Any]) -> dict[str, Any]:
        return AuditAgent().build_evidence_manifest(state)
