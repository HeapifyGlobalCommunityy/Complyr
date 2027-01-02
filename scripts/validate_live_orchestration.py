"""Validate an operator-approved RBI workflow through real API dependencies.

This runner never supplies synthetic facts, disables verification, or approves a
human decision. Exit 2 reports a missing prerequisite/review; exit 1 is a failure.
"""
import argparse
import json
import os
import sys
import time
from urllib.parse import urlparse

import httpx


def validate(client, workflow_id, operator_headers, tenant_headers, wait_seconds=30):
    def get(path, headers):
        response = client.get(path, headers=headers)
        response.raise_for_status()
        return response.json()

    run = get(f"/v1/orchestration/regulatory/runs/{workflow_id}", operator_headers)
    state = run.get("result") or {}
    document = (state.get("ingestion") or {}).get("document") or {}
    host = (urlparse(document.get("source_url", "")).hostname or "").lower()
    if host != "rbi.org.in" and not host.endswith(".rbi.org.in"):
        return {"status": "BLOCKED", "reason": "Approved persisted RBI source is required"}
    if (run.get("status") != "COMPLETED" or state.get("ingestion", {}).get("integration_mode") != "real_persisted" or
            state.get("verification", {}).get("verification_mode") != "full"):
        return {"status": "BLOCKED", "reason": "Graph A requires real persisted ingestion, full live verification and publication"}
    registered = get(f"/v1/orchestration/regulatory/runs/{workflow_id}/assessment-input", operator_headers)
    if registered["regulation"].get("is_sample_data", False):
        return {"status": "BLOCKED", "reason": "Synthetic regulatory inputs cannot pass live acceptance"}
    profile = get("/v1/orchestration/profile", tenant_headers)
    if (profile.get("metadata") or {}).get("is_sample_data"):
        return {"status": "BLOCKED", "reason": "Synthetic tenant facts cannot pass live acceptance"}
    response = client.post("/v1/orchestration/assessments/from-regulatory", headers=tenant_headers,
                           json={"regulatory_workflow_id": workflow_id, "regulation": registered["regulation"]})
    response.raise_for_status()
    event_id = response.json()["event_id"]
    deadline = time.monotonic() + wait_seconds
    while True:
        rows = get(f"/v1/orchestration/events/{event_id}/dispatch", tenant_headers)
        row = rows[0] if rows else {}
        assessment_id = row.get("assessment_workflow_id")
        if assessment_id:
            break
        if row.get("status") in {"RETRY", "CANCELLED"} or time.monotonic() >= deadline:
            return {"status": "BLOCKED", "event_id": event_id, "dispatch": rows,
                    "reason": "Dispatch did not reach Graph B; inspect worker/dependency status"}
        time.sleep(1)
    assessment = get(f"/v1/orchestration/runs/{assessment_id}", tenant_headers)
    result = assessment.get("result") or {}
    verification = result.get("verification") or {}
    if verification.get("verification_mode") != "full":
        return {"status": "BLOCKED", "workflow_id": assessment_id,
                "reason": "Graph B did not execute full live verification; degraded mode is not acceptance"}
    if assessment["status"] != "PLAN_APPROVED":
        return {"status": "BLOCKED", "workflow_id": assessment_id, "workflow_status": assessment["status"],
                "reason": "Complete required human reviews or inspect workflow failure, then rerun"}
    check = get(f"/v1/compliance/checks/{assessment_id}", tenant_headers)
    plan = get(f"/v1/compliance/remediate/{result['remediation']['remediation_id']}", tenant_headers)
    if check.get("source_event_id") != event_id or not plan.get("tickets"):
        return {"status": "FAILED", "workflow_id": assessment_id, "reason": "Operational record linkage is incomplete"}
    return {"status": "PASSED", "workflow_id": assessment_id, "event_id": event_id,
            "remediation_id": plan["remediation_id"], "operational_review_status": plan["review_status"],
            "closure_verified": plan["closure_verified"], "note": "Live integration passed; operational quorum/evidence closure still apply"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--workflow-id", default=os.getenv("COMPLYR_APPROVED_REGULATORY_WORKFLOW"))
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--wait-seconds", type=int, choices=range(1, 46), default=30)
    args = parser.parse_args(argv)
    operator = os.getenv("COMPLYR_OPERATOR_API_KEY", "")
    tenant = os.getenv("COMPLYR_TENANT_API_KEY", "")
    prerequisites = {"operator_api_key": bool(operator), "tenant_api_key": bool(tenant),
                     "approved_regulatory_workflow": bool(args.workflow_id)}
    if args.preflight or not all(prerequisites.values()):
        print(json.dumps({"status": "READY_FOR_API_CHECK" if all(prerequisites.values()) else "BLOCKED",
                          "prerequisites": prerequisites, "server_model_credentials": "NOT_CHECKED"}))
        return 0 if all(prerequisites.values()) else 2
    url = urlparse(args.base_url)
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
        print(json.dumps({"status": "BLOCKED", "reason": "Use HTTPS except for localhost"}))
        return 2
    try:
        with httpx.Client(base_url=args.base_url, timeout=120) as client:
            result = validate(client, args.workflow_id, {"Authorization": "Bearer " + operator},
                              {"Authorization": "Bearer " + tenant}, args.wait_seconds)
    except httpx.HTTPError as exc:
        # Do not print request headers/credentials or arbitrary remote response bodies.
        result = {"status": "FAILED", "reason": type(exc).__name__}
    print(json.dumps(result))
    return {"PASSED": 0, "BLOCKED": 2}.get(result["status"], 1)


if __name__ == "__main__":
    sys.exit(main())
