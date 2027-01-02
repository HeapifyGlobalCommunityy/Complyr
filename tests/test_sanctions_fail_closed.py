"""Unavailable screening is never clearance; providers below are explicit test doubles."""
import hashlib
import json

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from app.kyc.router import router
from app.kyc.service import (
    SanctionsMatch, SanctionsScreenRequest, orchestrate_sanctions_screening,
)


class ProviderDouble:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error
        self.calls = []

    def screen(self, query_name, *, min_score):
        self.calls.append((query_name, min_score))
        if self.error is not None:
            raise self.error
        return self.result


def request(**overrides):
    return SanctionsScreenRequest(subject_ref="synthetic-subject", query_name="Synthetic Test Entity", **overrides)


def assert_unavailable(result, reason):
    assert result.verdict == "SCREENING_UNAVAILABLE"
    assert result.screening_status == "UNAVAILABLE"
    assert result.unavailable_reason == reason
    assert result.human_review_required is True
    assert result.matches == []


@pytest.mark.parametrize("review", [{}, {
    "false_positive_rationale": "Caller says this is safe", "reviewer_id": "self-declared-reviewer",
}])
def test_missing_provider_cannot_clear_or_be_overridden(review):
    assert_unavailable(orchestrate_sanctions_screening(request(**review)), "PROVIDER_NOT_CONFIGURED")


@pytest.mark.parametrize("error", [TimeoutError("private payload"), ConnectionError("secret endpoint"),
                                        RuntimeError("credential=do-not-leak")])
def test_provider_failure_is_sanitized_and_requires_review(error):
    result = orchestrate_sanctions_screening(request(), ProviderDouble(error=error))
    assert_unavailable(result, "PROVIDER_ERROR")
    assert str(error) not in result.model_dump_json()


@pytest.mark.parametrize("invalid", [None, {}, (), "CLEAR", [None], [{"entity_id": "unvalidated"}]])
def test_invalid_provider_response_is_not_a_successful_empty_screen(invalid):
    assert_unavailable(orchestrate_sanctions_screening(request(), ProviderDouble(invalid)),
                       "INVALID_PROVIDER_RESPONSE")


def test_successful_provider_no_match_still_clears():
    provider = ProviderDouble([])
    result = orchestrate_sanctions_screening(request(min_score=0.9), provider)
    assert provider.calls == [("Synthetic Test Entity", 0.9)]
    assert result.verdict == "CLEAR"
    assert result.screening_status == "COMPLETED"
    assert result.unavailable_reason is None
    assert result.human_review_required is False


@pytest.mark.parametrize("review,verdict,needs_review", [
    ({}, "POTENTIAL_MATCH", True),
    ({"reviewer_id": "demo-reviewer", "false_positive_rationale": "Synthetic documented rationale"},
     "FALSE_POSITIVE_DOCUMENTED", False),
])
def test_existing_matching_outcomes_are_preserved(review, verdict, needs_review):
    match = SanctionsMatch(entity_id="SYNTHETIC-1", matched_name="Synthetic Test Entity",
                           dataset="synthetic-test-only", score=0.9)
    result = orchestrate_sanctions_screening(request(**review), ProviderDouble([match]))
    assert result.verdict == verdict
    assert result.matches == [match]
    assert result.screening_status == "COMPLETED"
    assert result.human_review_required is needs_review


def test_unavailable_receipt_covers_screening_status_without_name_or_error_text():
    req = request()
    result = orchestrate_sanctions_screening(req)
    receipt = {"screening_id": result.screening_id, "subject_ref": req.subject_ref,
               "verdict": result.verdict, "match_ids": [], "reviewer_id": req.reviewer_id,
               "screening_status": "UNAVAILABLE", "unavailable_reason": "PROVIDER_NOT_CONFIGURED"}
    assert result.evidence_sha256 == hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest()
    assert req.query_name not in result.model_dump_json()


@pytest.mark.parametrize("provider,reason", [
    (None, "PROVIDER_NOT_CONFIGURED"),
    (ProviderDouble(error=TimeoutError("do-not-leak")), "PROVIDER_ERROR"),
])
def test_api_missing_or_failed_dependency_returns_explicit_unavailable(provider, reason):
    app = FastAPI()
    app.state.sanctions_provider = provider

    @app.middleware("http")
    async def test_identity(req: Request, call_next):
        # Route-level unit fixture only; production authentication is not replaced.
        if req.headers.get("X-Test-Tenant"):
            req.state.tenant_id = req.headers["X-Test-Tenant"]
        return await call_next(req)

    app.include_router(router)
    with TestClient(app) as client:
        assert client.post("/v1/kyc/sanctions/screen", json=request().model_dump()).status_code == 401
        response = client.post("/v1/kyc/sanctions/screen", headers={"X-Test-Tenant": "synthetic-tenant"},
                               json=request().model_dump())
    assert response.status_code == 200
    body = response.json()
    assert body["verdict"] == "SCREENING_UNAVAILABLE"
    assert body["screening_status"] == "UNAVAILABLE"
    assert body["unavailable_reason"] == reason
    assert body["human_review_required"] is True
