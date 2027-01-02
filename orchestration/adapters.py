from __future__ import annotations

import asyncio
import base64
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, TypeVar

import httpx
from sqlalchemy import desc, select

from .contracts import ApplicabilityDecision, VerificationDecision, utcnow
from .audit_agent import AuditAgent
from .production_agents import (OpenAICompatibleVerifierLLM, ProfileTenantGraphRepo,
                                SqlAlchemyCorpusRepo, UnavailableVerifierLLM,
                                serialize_diff_job, serialize_version)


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
    """Retry transient agent calls with a short bounded backoff."""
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
        # Real execution is opt-in so legacy contract payloads cannot accidentally
        # trigger a network fetch merely because they contain a source URL.
        if document.get("ingestion_mode") in {"persisted", "fetch", "pdf"}:
            return self._invoke_real(document)
        return self._invoke_contract(document)

    def _invoke_real(self, request: dict[str, Any]) -> dict[str, Any]:
        from app.crawler import Candidate, process_candidate, process_pdf_content
        from app.db import SessionLocal
        from app.models import Document, DocumentVersion

        version_id = request.get("version_id")
        if version_id is None:
            source_url = request.get("source_url")
            if not source_url:
                raise InvalidAgentOutput("source_url is required for fetch/pdf ingestion modes")
            candidate = Candidate(
                url=source_url, title=request.get("title") or "RBI regulatory document",
                source_name=request.get("source_name") or "orchestration",
                listing_url=request.get("source_page_url") or source_url,
            )
            if encoded := request.get("pdf_base64"):
                process_pdf_content(candidate, base64.b64decode(encoded), request.get("content_type", "application/pdf"))
            else:
                timeout = httpx.Timeout(45, connect=15)
                with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                    process_candidate(candidate, client)
            with SessionLocal() as session:
                doc = session.scalar(select(Document).where(Document.source_url == source_url))
                if not doc:
                    raise InvalidAgentOutput("ingestion completed without a persisted document")
                version_id = session.scalar(
                    select(DocumentVersion.id).where(DocumentVersion.document_id == doc.id)
                    .order_by(desc(DocumentVersion.fetched_at), desc(DocumentVersion.id)).limit(1)
                )
        with SessionLocal() as session:
            version = session.get(DocumentVersion, int(version_id))
            if not version:
                raise InvalidAgentOutput(f"persisted document version {version_id} was not found")
            value = serialize_version(version)
        if not value["valid"]:
            raise InvalidAgentOutput("persisted document version has no extracted text")
        return {"document": value, "provenance": value.get("source_url"),
                "integration_mode": "real_persisted", "agent_version": self.agent_version,
                "processed_at": utcnow()}

    def _invoke_contract(self, document: dict[str, Any]) -> dict[str, Any]:
        required = {"document_id", "version_id", "title", "content_hash", "artifact_ref"}
        if missing := required - document.keys():
            raise InvalidAgentOutput(f"missing ingestion fields: {sorted(missing)}")
        if not document.get("valid", True):
            raise InvalidAgentOutput("document failed extraction/quality validation")
        return {"document": document, "provenance": document.get("source_url"),
                "integration_mode": "contract_input", "agent_version": self.agent_version,
                "processed_at": utcnow()}


class SemanticDiffAdapter:
    agent_version = "app.semantic_diff/main"

    def invoke(self, ingestion: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
        if ingestion.get("integration_mode") == "real_persisted":
            if previous is None or previous.get("version_id") is None:
                return {"changes": [], "review_required": True, "reason": "previous persisted version missing",
                        "integration_mode": "real_persisted", "agent_version": self.agent_version}
            from app.db import SessionLocal
            from app.semantic_diff.engine import execute_semantic_diff
            with SessionLocal() as session:
                job = execute_semantic_diff(session, int(previous["version_id"]),
                                            int(ingestion["document"]["version_id"]))
                result = serialize_diff_job(job)
            return {**result, "integration_mode": "real_persisted", "agent_version": self.agent_version}
        # Backward-compatible contract input. This is explicitly identified and never
        # represented as execution of the persisted semantic-diff agent.
        supplied = ingestion["document"].get("semantic_changes")
        if previous is None and supplied is None:
            return {"changes": [], "review_required": True, "reason": "previous version missing",
                    "integration_mode": "contract_input", "agent_version": self.agent_version}
        changes = supplied or []
        for change in changes:
            if not change.get("new_text_span") or not change.get("citation"):
                raise InvalidAgentOutput("semantic change lacks exact text span or citation")
        return {"changes": changes, "review_required": any(c.get("requires_human_review", False) for c in changes),
                "integration_mode": "contract_input", "agent_version": self.agent_version}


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
    agent_version = "VerifierAgent"

    @staticmethod
    def _run(coro):
        return asyncio.run(coro)

    def _real_verify(self, *, content: str, changes: list[dict[str, Any]], tenant_id: str,
                     profile: dict[str, Any] | None = None, risk_level: str | None = None) -> dict[str, Any]:
        from verifier_agent.verifier.agent import VerifierAgent
        from verifier_agent.verifier.schemas import Citation, OutputType, VerifyRequest

        citations = [Citation(document_id=str(change["document_id"]), clause_id=change["clause_id"],
                              quote=change.get("new_text_span"), page=change.get("new_page"))
                     for change in changes if change.get("document_id") and change.get("clause_id")]
        try:
            llm = OpenAICompatibleVerifierLLM()
            skip_claims, mode, dependency_error = False, "full", None
        except RuntimeError as exc:
            llm = UnavailableVerifierLLM()
            skip_claims, mode, dependency_error = True, "deterministic_only", str(exc)
        agent = VerifierAgent(SqlAlchemyCorpusRepo(), ProfileTenantGraphRepo(tenant_id, profile or {}), llm)
        request = VerifyRequest(output_type=OutputType.change, content=content, citations=citations,
                                context={"tenant_profile": profile or {}, "risk_level": risk_level})
        result = self._run(agent.verify(request, tenant_id, skip_claims=skip_claims))
        mapping = {"verified": VerificationDecision.VERIFIED.value,
                   "needs_human": VerificationDecision.REVIEW_REQUIRED.value,
                   "partially_verified": VerificationDecision.REVIEW_REQUIRED.value,
                   "failed": VerificationDecision.FAILED_VERIFICATION.value}
        return {**result.model_dump(mode="json"), "decision": mapping[result.verdict.value],
                "verification_mode": mode, "dependency_error": dependency_error,
                "agent_version": self.agent_version, "verified_at": utcnow()}

    def verify_change(self, diff: dict[str, Any]) -> dict[str, Any]:
        if diff.get("integration_mode") == "real_persisted":
            content = "\n".join(change.get("summary") or change.get("new_text_span", "")
                                for change in diff.get("changes", []))
            return self._real_verify(content=content, changes=diff.get("changes", []), tenant_id="regulatory")
        changes = diff.get("changes", [])
        valid = bool(changes) and all(c.get("citation") and c.get("new_text_span") for c in changes)
        if diff.get("review_required"):
            decision = VerificationDecision.REVIEW_REQUIRED
        else:
            decision = VerificationDecision.VERIFIED if valid else VerificationDecision.FAILED_VERIFICATION
        return {"decision": decision.value, "citation_coverage": 1.0 if valid else 0.0,
                "verification_mode": "contract_input", "agent_version": f"{self.agent_version}/contract",
                "verified_at": utcnow()}

    def verify_impact(self, impact: dict[str, Any], state: dict[str, Any] | None = None) -> dict[str, Any]:
        state = state or {}
        event_changes = state.get("verified_change_event", {}).get("changes", [])
        if event_changes and all(change.get("document_id") and change.get("clause_id") for change in event_changes):
            content = "\n".join(item.get("explanation", "") for item in impact.get("impacts", []))
            return self._real_verify(content=content, changes=event_changes,
                                     tenant_id=state.get("tenant_id", "unknown"),
                                     profile=state.get("nbfc_profile", {}), risk_level="high")
        impacts = impact.get("impacts", [])
        grounded = bool(impacts) and all(i.get("supporting_clause_text") and i.get("supporting_clause_id") for i in impacts)
        decision = VerificationDecision.REVIEW_REQUIRED if impact.get("human_review_required") else (
            VerificationDecision.VERIFIED if grounded else VerificationDecision.FAILED_VERIFICATION)
        return {"decision": decision.value, "citation_coverage": 1.0 if grounded else 0.0,
                "verification_mode": "contract_input", "agent_version": f"{self.agent_version}/contract",
                "verified_at": utcnow()}


class RemediationAdapter:
    agent_version = "team3.RemediationAgent"

    def invoke(
        self,
        impact: dict[str, Any],
        profile: dict[str, Any],
        event: dict[str, Any],
        *,
        confidence: float,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        """confidence: the Applicability agent's confidence_score, the only real score in this workflow."""
        try:
            from team3_remediation.remediation_agent import RemediationAgent
            from team3_remediation.schemas import ImpactAssessmentInput
            from team3_remediation.human_review import HumanReviewAgent
            from team3_remediation.schemas import ReviewStatus

            impacts = impact.get("impacts") or []
            if not impacts:
                raise InvalidAgentOutput("No grounded impacts are available for remediation")
            if len({item["impact_id"] for item in impacts}) != len(impacts):
                raise InvalidAgentOutput("Impact IDs must be unique")
            plans = []
            links = []
            for item in impacts:
                citations = [change["citation"] for change in event.get("changes", [])
                             if change.get("clause_id") == item["supporting_clause_id"] and change.get("citation")]
                # Preserve explicit contract-input callers, without cross-linking
                # another clause's citation in the persisted-corpus path.
                if not citations and any(c.get("clause_id") for c in event.get("changes", [])):
                    raise InvalidAgentOutput("Impact lacks a matching published clause citation")
                payload = ImpactAssessmentInput(
                    impact_id=item["impact_id"], regulation_source=impact["regulation_title"],
                    clause_id=item["supporting_clause_id"], clause_text=item["supporting_clause_text"],
                    citations=citations or event.get("citations") or [item["supporting_clause_id"]],
                    nbfc_layer=profile.get("layer") or "UNKNOWN",
                    impacted_product=(profile.get("products_offered") or ["unspecified"])[0],
                    impacted_journey=profile.get("metadata", {}).get("journey") or "unspecified",
                    impacted_components=[item["business_area"]], gap_description=item["explanation"],
                    risk_severity=item["severity"], verification_confidence=confidence)
                plan = RemediationAgent().generate_remediation_plan(payload)
                plans.append(plan)
                links.append({"impact_id": item["impact_id"], "clause_id": item["supporting_clause_id"],
                              "source_plan_id": plan.remediation_id})
            result = plans[0].model_copy(deep=True)
            if len(plans) > 1:
                result.remediation_id = f"REM-{uuid.uuid4().hex.upper()}"
                result.impact_id = impact["assessment_id"]
                result.summary = "\n".join(plan.summary for plan in plans)
                for field in ("policy_redlines", "control_specifications", "tickets", "test_cases", "vendor_items"):
                    combined = []
                    for plan in plans:
                        for artifact in getattr(plan, field):
                            artifact = artifact.model_copy(deep=True)
                            # Team templates reuse control/test IDs. Namespace
                            # copies so the operational action store keeps all.
                            for key in ("control_id", "ticket_id", "test_id"):
                                if hasattr(artifact, key):
                                    setattr(artifact, key, f"{plan.remediation_id}:{getattr(artifact, key)}")
                            combined.append(artifact)
                    setattr(result, field, combined)
                result.assigned_reviewers = sorted({role for plan in plans for role in plan.assigned_reviewers})
                result.human_review_required = any(plan.human_review_required for plan in plans)
                result.review_status = (ReviewStatus.BLOCKED_LOW_CONFIDENCE if
                    any(plan.review_status == ReviewStatus.BLOCKED_LOW_CONFIDENCE for plan in plans) else
                    ReviewStatus.PENDING_APPROVAL)
            if feedback:
                for ticket in result.tickets:
                    ticket.acceptance_criteria.append(f"Reviewer Revision: {feedback}")
            result.audit_hash = HumanReviewAgent().compute_plan_hash(result)
            return {**result.model_dump(mode="json"), "agent_version": self.agent_version,
                    "impact_plan_links": links, "covered_impact_ids": [item["impact_id"] for item in impacts],
                    "review_feedback": feedback,
                    "implementation_status": "NOT_STARTED", "closure_verified": False}
        except Exception as exc:
            raise AgentUnavailable(f"remediation invocation failed: {exc}") from exc


class AuditAdapter:
    agent_version = AuditAgent.version

    def invoke(self, state: dict[str, Any]) -> dict[str, Any]:
        return AuditAgent().build_evidence_manifest(state)
