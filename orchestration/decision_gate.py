"""Optional Jev typed decision gates.

Jev may recommend safe workflow routing and reviewer assignment. It is never allowed
to verify regulatory claims, authorize remediation, weaken tenant boundaries, or mark
implementation/closure complete.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any

import httpx

from .contracts import utcnow


class DecisionGateError(RuntimeError):
    pass


@dataclass(frozen=True)
class ChoiceQuestion:
    instructions: str
    criteria: dict[str, str]
    minimum_confidence: float = 0.80


class JevDecisionGate:
    """Raw HTTP Jev client with deterministic, review-safe fallback behavior."""

    def __init__(self, *, api_key: str | None = None, endpoint: str | None = None,
                 model: str | None = None, timeout: float = 8.0,
                 client: httpx.Client | None = None):
        self.api_key = api_key if api_key is not None else os.getenv("TYPESAFE_API_KEY")
        self.endpoint = endpoint or os.getenv("JEV_API_URL", "https://api.typesafe.ai/v1/systemone")
        self.model = model or os.getenv("JEV_MODEL", "jev-latest")
        self.timeout = timeout
        self.client = client

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def decide(self, *, gate: str, state: dict[str, Any], questions: dict[str, ChoiceQuestion],
               fallbacks: dict[str, str]) -> dict[str, Any]:
        state_hash = hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()
        if not self.enabled:
            return self._fallback(gate, questions, fallbacks, state_hash, "TYPESAFE_API_KEY is not configured")
        payload = {"model": self.model, "state": state, "questions": {
            name: {"type": "choice", "instructions": question.instructions, "criteria": question.criteria}
            for name, question in questions.items()}}
        owns_client = self.client is None
        client = self.client or httpx.Client(timeout=self.timeout)
        try:
            response = client.post(self.endpoint, headers={"Authorization": f"Bearer {self.api_key}",
                                   "Content-Type": "application/json"}, json=payload)
            response.raise_for_status()
            body = response.json()
            answers = body.get("answers", {})
            decisions, review = {}, False
            for name, question in questions.items():
                answer = answers.get(name, {})
                choice, confidence = answer.get("choice"), float(answer.get("confidence", 0.0))
                if choice not in question.criteria or confidence < question.minimum_confidence:
                    choice, review = fallbacks[name], True
                decisions[name] = {"choice": choice, "confidence": confidence,
                                   "probabilities": answer.get("probabilities", {})}
            return {"gate": gate, "provider": "typesafe_jev", "model": body.get("model", self.model),
                    "decisions": decisions, "requires_review": review, "state_hash": state_hash,
                    "decided_at": utcnow(), "usage": body.get("usage", {})}
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            return self._fallback(gate, questions, fallbacks, state_hash,
                                  f"{type(exc).__name__}: {exc}")
        finally:
            if owns_client: client.close()

    def _fallback(self, gate, questions, fallbacks, state_hash, reason):
        return {"gate": gate, "provider": "deterministic_fallback", "model": None,
                "decisions": {name: {"choice": fallbacks[name], "confidence": 1.0,
                                      "probabilities": {fallbacks[name]: 1.0}}
                              for name in questions},
                "requires_review": True, "fallback_reason": reason, "state_hash": state_hash,
                "decided_at": utcnow(), "usage": {}}


def regulatory_review_gate(gate: JevDecisionGate, state: dict[str, Any]) -> dict[str, Any]:
    diff = state.get("diff", {})
    changes = diff.get("changes", [])
    return gate.decide(gate="regulatory_interpretation_triage",
        state={"change_count": len(changes), "change_categories": [c.get("change_category") for c in changes],
               "confidence_scores": [c.get("confidence_score") for c in changes],
               "review_flags": [c.get("requires_human_review", False) for c in changes],
               "verification_decision": state.get("verification", {}).get("decision"),
               "citation_coverage": state.get("verification", {}).get("citation_coverage")},
        questions={"review_route": ChoiceQuestion(
            "Select the safe next review action for this unverified regulatory interpretation.",
            {"HUMAN_REVIEW": "Route to a compliance/legal reviewer now.",
             "REQUEST_EVIDENCE": "Request missing source evidence before reviewer determination."}, 0.85)},
        fallbacks={"review_route": "HUMAN_REVIEW"})


def applicability_review_gate(gate: JevDecisionGate, state: dict[str, Any]) -> dict[str, Any]:
    applicability = state.get("applicability", {})
    return gate.decide(gate="applicability_triage",
        state={"decision": applicability.get("decision"), "confidence_score": applicability.get("confidence_score"),
               "missing_information_flags": applicability.get("missing_information_flags", []),
               "human_review_triggers": applicability.get("human_review_triggers", []),
               "profile_fields_present": sorted(k for k, v in state.get("nbfc_profile", {}).items() if v is not None)},
        questions={"reviewer": ChoiceQuestion("Select the accountable reviewer for uncertain applicability.",
            {"COMPLIANCE": "Compliance owner for ordinary scope uncertainty.",
             "LEGAL": "Legal reviewer for interpretation or draft-instrument uncertainty.",
             "RISK": "Risk owner for material prudential or control uncertainty."}, 0.80)},
        fallbacks={"reviewer": "COMPLIANCE"})


def remediation_review_gate(gate: JevDecisionGate, state: dict[str, Any]) -> dict[str, Any]:
    impact = state.get("impact", {})
    return gate.decide(gate="remediation_reviewer_triage",
        state={"overall_severity": impact.get("overall_severity"),
               "total_impacts_count": impact.get("total_impacts_count"),
               "impacts_by_area": impact.get("impacts_by_area", {}),
               "human_review_required": impact.get("human_review_required", False),
               "assigned_reviewers": state.get("remediation", {}).get("assigned_reviewers", [])},
        questions={"review_tier": ChoiceQuestion("Select the minimum review tier for this remediation plan.",
            {"COMPLIANCE_MANAGER": "Low or medium operational risk.",
             "CRO": "High risk or material control impact.",
             "EXECUTIVE_QUORUM": "Critical, cross-functional, legal, or customer-impacting remediation."}, 0.85)},
        fallbacks={"review_tier": "EXECUTIVE_QUORUM"})
