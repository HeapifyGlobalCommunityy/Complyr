"""Deployment-tier policy and private/open-model routing (Llama 3, Gemma 2)."""
from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel

DeploymentTier = Literal["cloud", "india_vpc", "byoc", "hybrid"]

LOCAL_MODEL_PROFILES: dict[str, dict[str, str]] = {
    "llama3": {
        "model_id": "meta-llama/Llama-3.1-8B-Instruct",
        "runtime": "vllm_or_ollama",
        "data_egress": "none",
    },
    "gemma2": {
        "model_id": "google/gemma-2-9b-it",
        "runtime": "vllm_or_ollama",
        "data_egress": "none",
    },
    "nemotron_private": {
        "model_id": "nvidia/llama-3.1-nemotron-70b-instruct",
        "runtime": "nim_self_hosted",
        "data_egress": "none",
    },
}


class ModelProfile(BaseModel):
    alias: str
    model_id: str
    endpoint_url: str
    private_only: bool


class SovereignPolicy(BaseModel):
    tier: DeploymentTier
    india_residency_required: bool
    external_llm_egress_allowed: bool
    allowed_regions: list[str]
    selected_model: ModelProfile


def resolve_sovereign_policy(
    *,
    tier: DeploymentTier | None = None,
    model_alias: str | None = None,
    private_endpoint: str | None = None,
) -> SovereignPolicy:
    """Resolve effective sovereignty & model-egress policy from env or overrides."""
    raw_tier = (tier or os.getenv("COMPLYR_DEPLOYMENT_TIER", "india_vpc")).strip().lower()
    if raw_tier not in {"cloud", "india_vpc", "byoc", "hybrid"}:
        raise ValueError(f"Unsupported deployment tier: '{raw_tier}'")

    alias = (model_alias or os.getenv("COMPLYR_MODEL_PROFILE", "llama3")).strip().lower()
    if raw_tier == "byoc":
        if alias not in LOCAL_MODEL_PROFILES:
            raise ValueError(f"BYOC tier requires a private open-model profile ({sorted(LOCAL_MODEL_PROFILES)})")
        meta = LOCAL_MODEL_PROFILES[alias]
        endpoint = (private_endpoint or os.getenv("PRIVATE_LLM_BASE_URL", "http://127.0.0.1:11434/v1")).strip()
        return SovereignPolicy(
            tier="byoc",
            india_residency_required=True,
            external_llm_egress_allowed=False,
            allowed_regions=["on-prem", "ap-south-1", "ap-south-2"],
            selected_model=ModelProfile(
                alias=alias, model_id=meta["model_id"], endpoint_url=endpoint, private_only=True
            ),
        )

    if raw_tier == "india_vpc":
        meta = LOCAL_MODEL_PROFILES.get(alias, LOCAL_MODEL_PROFILES["llama3"])
        endpoint = (private_endpoint or os.getenv("PRIVATE_LLM_BASE_URL", "http://vllm.internal:8000/v1")).strip()
        return SovereignPolicy(
            tier="india_vpc",
            india_residency_required=True,
            external_llm_egress_allowed=False,
            allowed_regions=["ap-south-1", "ap-south-2"],
            selected_model=ModelProfile(
                alias=alias, model_id=meta["model_id"], endpoint_url=endpoint, private_only=True
            ),
        )

    if raw_tier == "hybrid":
        meta = LOCAL_MODEL_PROFILES.get(alias, LOCAL_MODEL_PROFILES["gemma2"])
        endpoint = (private_endpoint or os.getenv("PRIVATE_LLM_BASE_URL", "http://127.0.0.1:11434/v1")).strip()
        return SovereignPolicy(
            tier="hybrid",
            india_residency_required=True,
            external_llm_egress_allowed=False,  # sensitive customer rail stays private
            allowed_regions=["on-prem", "ap-south-1", "ap-south-2"],
            selected_model=ModelProfile(
                alias=alias, model_id=meta["model_id"], endpoint_url=endpoint, private_only=True
            ),
        )

    # Complyr Cloud tier (still India-resident by default)
    endpoint = (private_endpoint or os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")).strip()
    return SovereignPolicy(
        tier="cloud",
        india_residency_required=True,
        external_llm_egress_allowed=True,
        allowed_regions=["ap-south-1", "ap-south-2"],
        selected_model=ModelProfile(
            alias=alias,
            model_id=os.getenv("NEMOTRON_MODEL", "nvidia/llama-3.1-nemotron-70b-instruct"),
            endpoint_url=endpoint,
            private_only=False,
        ),
    )


def assert_egress_allowed(policy: SovereignPolicy, target_is_external: bool) -> None:
    """Fail-closed guard preventing external LLM calls on sovereign tiers."""
    if target_is_external and not policy.external_llm_egress_allowed:
        raise PermissionError(
            f"External LLM egress is blocked under deployment tier '{policy.tier}'."
        )
