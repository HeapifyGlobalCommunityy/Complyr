"""Opt-in real API/Redis/Celery/PostgreSQL acceptance; never uses an eager task.

Run only against an isolated local validation deployment. Set
COMPLYR_ATLAS_E2E_URL and COMPLYR_ATLAS_E2E_KEY privately. The key must belong
to a disposable tenant and grant graph:read and graph:write. This test creates
synthetic intake/graph/audit records, not real regulatory assertions.
"""
import os
import time
from urllib.parse import urlsplit
import uuid

import httpx
import pytest


def test_real_worker_upload_review_graph_and_evidence_pack():
    base, key = os.getenv("COMPLYR_ATLAS_E2E_URL"), os.getenv("COMPLYR_ATLAS_E2E_KEY")
    if not base or not key:
        pytest.skip("Real Atlas worker deployment not configured")
    if urlsplit(base).hostname not in {"localhost", "127.0.0.1", "host.docker.internal"}:
        pytest.fail("Acceptance test refuses non-local deployments")
    prefix = "/v1/atlas/imports"
    filename = f"acceptance-{uuid.uuid4().hex}.csv"
    source = (b"control,owner,risk,system,evidence\nReview LSP contracts,Compliance,HIGH,LOS,\n"
              b"Retention register,,LOW,LMS,unverified-file.pdf\n")
    with httpx.Client(base_url=base, timeout=10) as client:
        assert client.get(prefix).status_code == 401
        client.headers["Authorization"] = "Bearer " + key
        query = {"filename": filename, "source_kind": "risk_register"}
        response = client.post(prefix, params=query, content=source)
        assert response.status_code == 202
        import_id = response.json()["import_id"]
        replay = client.post(prefix, params=query, content=source)
        assert replay.json()["import_id"] == import_id
        path = f"{prefix}/{import_id}"
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            current = client.get(path)
            current.raise_for_status()
            if current.json()["status"] in {"READY_FOR_REVIEW", "FAILED"}:
                break
            time.sleep(0.25)
        assert current.json()["status"] == "READY_FOR_REVIEW", current.json()
        assert client.get(path + "/graph").json()["total_nodes"] == 0
        mappings = client.get(path + "/mappings").json()["mappings"]
        assert len(mappings) == 2 and any(m["proposal"]["low_confidence"] for m in mappings)
        assert any(m["proposal"]["high_risk"] for m in mappings)
        assert client.post(path + "/evidence-pack").status_code == 409
        body = {"confirm_human_review": True, "reviewer_name": "Synthetic acceptance reviewer",
                "comments": "Inspected synthetic source rows; no compliance certification",
                "decisions": [{"mapping_id": m["mapping_id"], "decision": "APPROVED",
                               "corrections": {"owner": "Validated compliance owner"}} for m in mappings]}
        reviewed = client.post(path + "/review", json=body)
        assert reviewed.status_code == 200
        assert client.post(path + "/review", json=body).json() == reviewed.json()
        assert client.get(path).json()["review_progress"] == {
            "total": 2, "pending": 0, "approved": 2, "rejected": 0, "complete": True}
        graph = client.get(path + "/graph").json()
        assert len([n for n in graph["nodes"] if n["node_type"] == "CONTROL"]) == 2
        assert any(n["title"] == "Validated compliance owner" for n in graph["nodes"])
        assert all(n["attributes"]["evidence_gap"] for n in graph["nodes"])
        pack = client.post(path + "/evidence-pack")
        assert pack.status_code == 200
        verified = client.get(path + f"/evidence-packs/{pack.json()['pack_id']}/verify")
        assert verified.status_code == 200 and verified.json()["valid"]
        assert pack.json()["event_count"] == 5  # replay did not append duplicate decisions
