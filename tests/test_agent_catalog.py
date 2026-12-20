from agents import AGENTS, get_agent, validate_registry


def test_all_agents_have_one_canonical_catalog():
    validate_registry()
    assert len(AGENTS) == 8
    assert get_agent("verifier").graph == "both"
    assert all(agent.responsibility and agent.implementation and agent.adapter for agent in AGENTS)
