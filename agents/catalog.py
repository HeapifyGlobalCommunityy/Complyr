"""Canonical catalog for every agent used by the two LangGraph workflows."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentRegistration:
    name: str
    responsibility: str
    implementation: str
    adapter: str
    graph: str
    integration: str


AGENTS = (
    AgentRegistration("ingestion", "Download, OCR, normalize and version regulations",
                      "app.crawler/app.extract", "IngestionAdapter", "regulatory", "real-persisted + contract compatibility"),
    AgentRegistration("semantic_diff", "Find substantive regulatory changes",
                      "app.semantic_diff.engine", "SemanticDiffAdapter", "regulatory", "real-persisted + contract compatibility"),
    AgentRegistration("applicability", "Decide whether a change applies to an NBFC",
                      "compli_core.agent3_applicability", "ApplicabilityAdapter", "assessment", "direct"),
    AgentRegistration("impact", "Map a change to policies, controls, systems, vendors and journeys",
                      "compli_core.agent4_impact", "ImpactAdapter", "assessment", "direct"),
    AgentRegistration("verifier", "Reject conclusions unsupported by exact source text",
                      "verifier_agent.verifier", "VerifierAdapter", "both", "real + explicit operating modes"),
    AgentRegistration("remediation", "Draft actions, controls, tickets and test cases",
                      "team3_remediation.remediation_agent", "RemediationAdapter", "assessment", "direct"),
    AgentRegistration("human_review", "Route uncertain or high-risk decisions to named people",
                      "team3_remediation.human_review + LangGraph interrupt", "LangGraph interrupt", "both", "direct"),
    AgentRegistration("audit", "Create the evidence manifest and change history",
                      "orchestration.audit_agent", "AuditAdapter", "assessment", "direct-local"),
)


def get_agent(name: str) -> AgentRegistration:
    for agent in AGENTS:
        if agent.name == name:
            return agent
    raise KeyError(f"unknown Complyr agent: {name}")


def validate_registry() -> None:
    expected = {"ingestion", "semantic_diff", "applicability", "impact", "verifier", "remediation", "human_review", "audit"}
    actual = {entry.name for entry in AGENTS}
    if actual != expected:
        raise RuntimeError(f"agent registry mismatch: missing={expected-actual}, extra={actual-expected}")
