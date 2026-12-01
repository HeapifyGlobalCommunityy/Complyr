from dataclasses import dataclass


@dataclass(frozen=True)
class AgentRegistration:
    name: str
    implementation: str
    adapter: str
    graph: str
    integration: str


AGENTS = (
    AgentRegistration("ingestion", "app.crawler/app.extract", "IngestionAdapter", "regulatory", "persisted-contract"),
    AgentRegistration("semantic_diff", "app.semantic_diff.engine", "SemanticDiffAdapter", "regulatory", "persisted-contract"),
    AgentRegistration("applicability", "compli_core.agent3_applicability", "ApplicabilityAdapter", "assessment", "direct"),
    AgentRegistration("impact", "compli_core.agent4_impact", "ImpactAdapter", "assessment", "direct"),
    AgentRegistration("verifier", "verifier_agent.verifier", "VerifierAdapter", "both", "deterministic-contract"),
    AgentRegistration("remediation", "team3_remediation.remediation_agent", "RemediationAdapter", "assessment", "direct"),
    AgentRegistration("human_review", "team3_remediation.human_review + LangGraph interrupt", "LangGraph interrupt", "both", "direct"),
    AgentRegistration("audit", "orchestration.audit_agent", "AuditAdapter", "assessment", "direct-local"),
)


def validate_registry() -> None:
    expected = {"ingestion", "semantic_diff", "applicability", "impact", "verifier", "remediation", "human_review", "audit"}
    actual = {entry.name for entry in AGENTS}
    if actual != expected:
        raise RuntimeError(f"agent registry mismatch: missing={expected-actual}, extra={actual-expected}")
