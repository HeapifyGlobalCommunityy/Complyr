"""Backward-compatible import path for the canonical agent catalog."""

from agents.catalog import AGENTS, AgentRegistration, get_agent, validate_registry

__all__ = ["AGENTS", "AgentRegistration", "get_agent", "validate_registry"]
