"""Transactional read-model handoff into existing compliance/remediation tables."""
import hashlib
import json

from .contracts import utcnow


def assessment_record(state: dict, status: str) -> dict:
    """Keep workflow outcomes advisory; a plan never proves compliance/closure."""
    verification = state.get("verification") or {}
    impact = state.get("impact") or {}
    event = state["verified_change_event"]
    profile = state["nbfc_profile"]
    obligations = []
    for item in impact.get("impacts", []):
        citations = [c["citation"] for c in event.get("changes", [])
                     if c.get("clause_id") == item["supporting_clause_id"] and c.get("citation")]
        obligations.append({"source": impact.get("regulation_title", ""),
            "clause": item["supporting_clause_id"], "issue": item["explanation"],
            "required_action": "; ".join(item.get("recommended_actions") or []),
            "deadline": None, "citations": citations, "obligation_id": item["impact_id"]})
    full = verification.get("verification_mode") == "full" and verification.get("decision") == "VERIFIED"
    result = {"check_id": state["workflow_id"], "workflow_id": state["workflow_id"],
        "workflow_status": status, "status": "AT_RISK" if full and status == "PLAN_APPROVED" else "PENDING_REVIEW",
        "confidence": verification.get("confidence", 0.0) if full else 0.0,
        "impacted_obligations": obligations, "recommended_controls": [], "evidence_status": "UNKNOWN",
        "human_review_required": True,
        "verification": {"verdict": verification.get("verdict", "needs_human"),
            "action": verification.get("action", "escalate"), "confidence": verification.get("confidence", 0.0),
            "citation_coverage": verification.get("citation_coverage", 0.0),
            "claims": verification.get("claim_results", []), "citations": verification.get("citation_results", []),
            "failed_checks": verification.get("failed_checks", []), "human_review_required": True,
            "created_at": verification.get("verified_at") or utcnow(),
            "sha256": verification.get("sha256") or "", "verification_mode": verification.get("verification_mode")},
        "regulatory_text": event.get("changes", []), "market_practice": [], "ai_recommendations": [],
        "assumptions": {"items": ["Workflow projection; operational approval and evidence closure are separate gates."]},
        "failed_checks": verification.get("failed_checks", []),
        "product": ", ".join(profile.get("products_offered") or []) or "unspecified",
        "journey": profile.get("metadata", {}).get("journey") or "unspecified", "vendor": None,
        "created_at": state.get("audit", [{}])[0].get("at") if state.get("audit") else utcnow(),
        "latency_ms": 0, "time_to_first_impact_ms": None,
        "request_sha256": state["idempotency_key"], "remediation_id": (state.get("remediation") or {}).get("remediation_id"),
        "source_event_id": event["event_id"], "integration": state.get("integration"),
        "is_sample_data": state["regulation"].get("is_sample_data", False)}
    result["sha256"] = hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()
    return result


def project_assessment(conn, tenant_id: str, status: str, state: dict):
    if (state.get("integration") or {}).get("mode") != "persisted_tenant_profile":
        return  # Preserve the original caller-input/development contract.
    conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
    value = assessment_record(state, status)
    conn.execute("INSERT INTO reg_assessments(tenant_id,check_id,result_json,updated_at) VALUES (%s,%s,%s::jsonb,now()) "
                 "ON CONFLICT(tenant_id,check_id) DO UPDATE SET result_json=excluded.result_json,updated_at=now()",
                 (tenant_id, state["workflow_id"], json.dumps(value, default=str)))
    # Only release a Graph-approved plan into the operational review queue.
    # Never convert the single Graph decision into Team 3's full approval quorum.
    if status != "PLAN_APPROVED" or not state.get("remediation"):
        return
    from team3_remediation.schemas import RemediationPlan, ReviewStatus
    from team3_remediation.human_review import HumanReviewAgent
    raw = {**state["remediation"], "review_status": ReviewStatus.PENDING_APPROVAL.value,
           "review_decisions": [], "closure_verified": False, "human_review_required": True}
    if (state.get("applicability") or {}).get("confidence_score", 0.0) < 0.8:
        raw["review_status"] = ReviewStatus.BLOCKED_LOW_CONFIDENCE.value
    if not raw.get("assigned_reviewers"):
        raw["assigned_reviewers"] = ["COMPLIANCE_MANAGER"]
    plan = RemediationPlan.model_validate(raw)
    plan.audit_hash = HumanReviewAgent().compute_plan_hash(plan)
    payload = {**plan.model_dump(mode="json"), "source_workflow_id": state["workflow_id"],
               "source_workflow_status": status,
               "impact_plan_links": state["remediation"].get("impact_plan_links", [])}
    conn.execute("INSERT INTO remediation_plans(remediation_id,impact_id,tenant_id,review_status,human_review_required,"
                 "audit_hash,plan_json,created_at,updated_at) VALUES (%s,%s,%s,%s,true,%s,%s::jsonb,now(),now()) "
                 "ON CONFLICT(remediation_id) DO NOTHING",
                 (plan.remediation_id, plan.impact_id, tenant_id, plan.review_status.value,
                  plan.audit_hash, json.dumps(payload)))
    # Replays must never overwrite operational decisions/actions/evidence.
    owner = conn.execute("SELECT tenant_id FROM remediation_plans WHERE remediation_id=%s AND tenant_id=%s",
                         (plan.remediation_id, tenant_id)).fetchone()
    if not owner:
        raise PermissionError("Operational remediation identity is unavailable in tenant scope")
