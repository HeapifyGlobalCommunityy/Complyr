from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .adapters import (AgentUnavailable, ApplicabilityAdapter, AuditAdapter, ImpactAdapter,
                       IngestionAdapter, RemediationAdapter, SemanticDiffAdapter, VerifierAdapter,
                       run_with_retry)
from .contracts import AssessmentState, RegulatoryState, audit_event, utcnow
from .decision_gate import (JevDecisionGate, applicability_review_gate,
                            regulatory_review_gate, remediation_review_gate)


def _failure(state: dict[str, Any], stage: str, exc: Exception) -> dict[str, Any]:
    retryable = isinstance(exc, AgentUnavailable)
    return {
        "status": "FAILED",
        "error": {
            "stage": stage,
            "type": type(exc).__name__,
            "message": str(exc),
            "retryable": retryable,
        },
        "audit": audit_event(
            state,
            "stage.failed",
            stage=stage,
            error_type=type(exc).__name__,
            retryable=retryable,
        ),
    }


def build_regulatory_graph(checkpointer=None):
    ingest, differ, verifier = IngestionAdapter(), SemanticDiffAdapter(), VerifierAdapter()
    jev = JevDecisionGate()

    def ingestion_node(state: RegulatoryState):
        try:
            value = ingest.invoke(state["document"])
            return {"ingestion": value, "status": "INGESTED", "audit": audit_event(state, "ingestion.completed")}
        except Exception as exc: return _failure(state, "ingestion", exc)

    def diff_node(state: RegulatoryState):
        try:
            value = run_with_retry(lambda: differ.invoke(state["ingestion"], state.get("previous_document")))
            return {"diff": value, "status": "DIFFED", "audit": audit_event(state, "semantic_diff.completed", count=len(value["changes"]))}
        except Exception as exc: return _failure(state, "semantic_diff", exc)

    def verify_node(state: RegulatoryState):
        try:
            value = verifier.verify_change(state["diff"])
            return {"verification": value, "status": value["decision"], "audit": audit_event(state, "verification.completed", decision=value["decision"])}
        except Exception as exc: return _failure(state, "verification", exc)

    def review_node(state: RegulatoryState):
        gate_result = state.get("decision_gates", {}).get("regulatory_interpretation_triage", {})
        route = gate_result.get("decisions", {}).get("review_route", {}).get("choice", "HUMAN_REVIEW")
        decision = interrupt({"kind": "REGULATORY_EVIDENCE_REQUEST" if route == "REQUEST_EVIDENCE" else "REGULATORY_INTERPRETATION_REVIEW",
                              "workflow_id": state["workflow_id"], "changes": state["diff"].get("changes", []),
                              "decision_gate": gate_result})
        approved = bool(decision.get("authenticated")) and decision.get("decision") == "APPROVED"
        return {"verification": {**state["verification"], "decision": "VERIFIED" if approved else "FAILED_VERIFICATION",
                "human_decision": decision}, "status": "VERIFIED" if approved else "BLOCKED",
                "audit": audit_event(state, "regulatory_review.completed", approved=approved, reviewer_id=decision.get("reviewer_id"))}

    def review_gate_node(state: RegulatoryState):
        result = regulatory_review_gate(jev, state)
        return {"decision_gates": {**state.get("decision_gates", {}), result["gate"]: result},
                "audit": audit_event(state, "decision_gate.completed", gate=result["gate"],
                                     provider=result["provider"], requires_review=result["requires_review"])}

    def publish_node(state: RegulatoryState):
        doc, diff = state["document"], state["diff"]
        event = {"event_id": f"rce-{state['idempotency_key'][:24]}", "workflow_id": state["workflow_id"],
                 "document_id": doc["document_id"], "version_id": doc["version_id"],
                 "content_hash": doc["content_hash"], "artifact_ref": doc["artifact_ref"],
                 "changes": diff["changes"], "citations": [c["citation"] for c in diff["changes"]],
                 "verified_at": utcnow(), "verification": state["verification"]}
        return {"verified_change_event": event, "status": "COMPLETED", "audit": audit_event(state, "change_event.published", event_id=event["event_id"])}

    graph = StateGraph(RegulatoryState)
    graph.add_node("ingestion", ingestion_node); graph.add_node("semantic_diff", diff_node)
    graph.add_node("verifier", verify_node); graph.add_node("regulatory_review_gate", review_gate_node)
    graph.add_node("interpretation_review", review_node)
    graph.add_node("publish", publish_node)
    graph.add_edge(START, "ingestion")
    graph.add_conditional_edges("ingestion", lambda s: "stop" if s["status"] == "FAILED" else "continue", {"stop": END, "continue": "semantic_diff"})
    graph.add_conditional_edges("semantic_diff", lambda s: "stop" if s["status"] == "FAILED" else "continue", {"stop": END, "continue": "verifier"})
    graph.add_conditional_edges("verifier", lambda s: s["verification"]["decision"] if s["status"] != "FAILED" else "FAILED",
        {"VERIFIED": "publish", "REVIEW_REQUIRED": "regulatory_review_gate", "FAILED_VERIFICATION": END, "FAILED": END})
    graph.add_edge("regulatory_review_gate", "interpretation_review")
    graph.add_conditional_edges("interpretation_review", lambda s: "publish" if s["status"] == "VERIFIED" else "stop", {"publish": "publish", "stop": END})
    graph.add_edge("publish", END)
    return graph.compile(checkpointer=checkpointer)


def build_assessment_graph(checkpointer=None):
    applicability, impact, verifier = ApplicabilityAdapter(), ImpactAdapter(), VerifierAdapter()
    remediation, auditor = RemediationAdapter(), AuditAdapter()
    jev = JevDecisionGate()

    def app_node(state: AssessmentState):
        try:
            value = run_with_retry(lambda: applicability.invoke(state["nbfc_profile"], state["regulation"]))
            return {"applicability": value, "status": value["decision"], "audit": audit_event(state, "applicability.completed", decision=value["decision"])}
        except Exception as exc: return _failure(state, "applicability", exc)

    def unknown_review(state: AssessmentState):
        gate_result = state.get("decision_gates", {}).get("applicability_triage", {})
        decision = interrupt({"kind": "APPLICABILITY_REVIEW", "workflow_id": state["workflow_id"], "tenant_id": state["tenant_id"],
                              "applicability": state["applicability"], "decision_gate": gate_result})
        approved = bool(decision.get("authenticated")) and decision.get("decision") == "APPROVED"
        value = {**state["applicability"], "decision": "APPLICABLE" if approved else "NOT_APPLICABLE", "human_decision": decision}
        return {"applicability": value, "status": value["decision"], "audit": audit_event(state, "applicability_review.completed", approved=approved)}

    def applicability_gate_node(state: AssessmentState):
        result = applicability_review_gate(jev, state)
        return {"decision_gates": {**state.get("decision_gates", {}), result["gate"]: result},
                "audit": audit_event(state, "decision_gate.completed", gate=result["gate"], provider=result["provider"])}

    def closure_node(state: AssessmentState):
        return {"closure": {"reason": "NOT_APPLICABLE", "recorded_at": utcnow()}, "status": "CLOSED_NOT_APPLICABLE",
                "audit": audit_event(state, "assessment.closed_not_applicable")}

    def impact_node(state: AssessmentState):
        try:
            value = run_with_retry(lambda: impact.invoke(state["applicability"], state["nbfc_profile"], state["regulation"]))
            return {"impact": value, "status": "IMPACTED", "audit": audit_event(state, "impact.completed", count=value["total_impacts_count"])}
        except Exception as exc: return _failure(state, "impact", exc)

    def verify_node(state: AssessmentState):
        try:
            value = verifier.verify_impact(state["impact"], state)
            return {"verification": value, "status": value["decision"], "audit": audit_event(state, "impact_verification.completed", decision=value["decision"])}
        except Exception as exc: return _failure(state, "impact_verification", exc)

    def remediation_node(state: AssessmentState):
        try:
            feedback = (state.get("approval") or {}).get("comments") if state.get("status") == "CHANGES_REQUESTED" else None
            value = run_with_retry(
                lambda: remediation.invoke(state["impact"], state["nbfc_profile"], state["verified_change_event"],
                                              confidence=state["applicability"]["confidence_score"], feedback=feedback)
            )
            event_name = "remediation.redrafted" if feedback else "remediation.drafted"
            return {"remediation": value, "status": "AWAITING_APPROVAL", "audit": audit_event(state, event_name, remediation_id=value["remediation_id"])}
        except Exception as exc: return _failure(state, "remediation", exc)

    def verification_review_node(state: AssessmentState):
        decision = interrupt({"kind": "IMPACT_VERIFICATION_REVIEW", "workflow_id": state["workflow_id"],
                              "tenant_id": state["tenant_id"], "impact": state["impact"]})
        approved = bool(decision.get("authenticated")) and decision.get("decision") == "APPROVED"
        return {"verification": {**state["verification"], "decision": "VERIFIED" if approved else "FAILED_VERIFICATION",
                "human_decision": decision}, "status": "VERIFIED" if approved else "FAILED_VERIFICATION",
                "audit": audit_event(state, "impact_verification_review.completed", approved=approved)}

    def human_node(state: AssessmentState):
        gate_result = state.get("decision_gates", {}).get("remediation_reviewer_triage", {})
        decision = interrupt({"kind": "REMEDIATION_PLAN_APPROVAL", "workflow_id": state["workflow_id"], "tenant_id": state["tenant_id"],
                              "remediation": state["remediation"], "decision_gate": gate_result,
                              "note": "Approval authorizes the plan; it does not prove implementation or closure."})
        authenticated = bool(decision.get("authenticated") and decision.get("reviewer_id") and decision.get("reviewer_role"))
        approved = authenticated and decision.get("decision") == "APPROVED"
        status = "PLAN_APPROVED" if approved else ("CHANGES_REQUESTED" if authenticated and decision.get("decision") == "CHANGES_REQUESTED" else "PLAN_REJECTED")
        return {"approval": decision, "remediation": {**state["remediation"], "review_status": status}, "status": status,
                "audit": audit_event(state, "remediation_review.completed", status=status, reviewer_id=decision.get("reviewer_id"))}

    def remediation_gate_node(state: AssessmentState):
        result = remediation_review_gate(jev, state)
        return {"decision_gates": {**state.get("decision_gates", {}), result["gate"]: result},
                "audit": audit_event(state, "decision_gate.completed", gate=result["gate"], provider=result["provider"])}

    def audit_node(state: AssessmentState):
        pack = auditor.invoke(state)
        return {"closure": {"plan_authorized": True, "implementation_status": "NOT_STARTED", "verified_closure": False, **pack},
                "status": "PLAN_APPROVED", "audit": audit_event(state, "audit_pack.created", evidence_pack_ref=pack["evidence_pack_ref"])}

    graph = StateGraph(AssessmentState)
    for name, node in [("applicability", app_node), ("applicability_gate", applicability_gate_node),
                       ("applicability_review", unknown_review), ("record_closure", closure_node),
                       ("impact", impact_node), ("verifier", verify_node), ("verification_review", verification_review_node), ("remediation", remediation_node),
                       ("remediation_gate", remediation_gate_node), ("human_review", human_node), ("audit", audit_node)]: graph.add_node(name, node)
    graph.add_edge(START, "applicability")
    graph.add_conditional_edges("applicability", lambda s: s["status"], {"APPLICABLE": "impact", "NOT_APPLICABLE": "record_closure", "UNKNOWN": "applicability_gate", "FAILED": END})
    graph.add_edge("applicability_gate", "applicability_review")
    graph.add_conditional_edges("applicability_review", lambda s: s["status"], {"APPLICABLE": "impact", "NOT_APPLICABLE": "record_closure"})
    graph.add_edge("record_closure", END)
    graph.add_conditional_edges("impact", lambda s: "stop" if s["status"] == "FAILED" else "continue",
                                {"stop": END, "continue": "verifier"})
    graph.add_conditional_edges("verifier", lambda s: s["status"], {"VERIFIED": "remediation", "REVIEW_REQUIRED": "verification_review", "FAILED_VERIFICATION": END, "FAILED": END})
    graph.add_conditional_edges("verification_review", lambda s: s["status"], {"VERIFIED": "remediation", "FAILED_VERIFICATION": END})
    graph.add_conditional_edges("remediation", lambda s: "stop" if s["status"] == "FAILED" else "continue",
                                {"stop": END, "continue": "remediation_gate"})
    graph.add_edge("remediation_gate", "human_review")
    graph.add_conditional_edges("human_review", lambda s: s["status"], {"PLAN_APPROVED": "audit", "PLAN_REJECTED": END, "CHANGES_REQUESTED": "remediation"})
    graph.add_edge("audit", END)
    return graph.compile(checkpointer=checkpointer)
