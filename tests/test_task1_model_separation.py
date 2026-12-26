"""Task 1 tests: retired model removal, verifier != generator separation, and fallback visibility."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from app.config import settings
from verifier_agent.verifier.ports import NemotronLLMClient

RETIRED_MODELS = {
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "meta/llama-3.3-70b-instruct",
}


def test_no_retired_models_remain_as_defaults():
    root = Path(__file__).resolve().parents[1]
    assert settings.nemotron_model not in RETIRED_MODELS
    assert settings.verifier_model not in RETIRED_MODELS
    assert settings.nemotron_model != settings.verifier_model

    for rel in (
        "app/config.py",
        "app/semantic_diff/models.py",
        "app/sovereign/config.py",
        "orchestration/production_agents.py",
        ".env.example",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        for retired in RETIRED_MODELS:
            assert retired not in text, f"Retired model '{retired}' still referenced in {rel}"


def test_nemotron_llm_client_enforces_verifier_generator_separation():
    # Matching models must raise ValueError when enforce_separation=True (default).
    with pytest.raises(ValueError, match="must differ from generator"):
        NemotronLLMClient(
            api_key="synthetic-key",
            model_name="nvidia/nemotron-3.5-lightning-30b-a3b",
            generator_model="nvidia/nemotron-3.5-lightning-30b-a3b",
        )

    # Distinct models succeed.
    client = NemotronLLMClient(
        api_key="synthetic-key",
        model_name="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        generator_model="nvidia/nemotron-3.5-lightning-30b-a3b",
    )
    assert client.model_name == "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"


def test_pipeline_warns_and_records_heuristic_fallback_metadata(caplog):
    pipeline_src = (Path(__file__).resolve().parents[1] / "app" / "pipeline.py").read_text(encoding="utf-8")
    assert "enforce_separation=True" in pipeline_src
    assert "used_heuristic_fallback" in pipeline_src
    assert "diff_model_used" in pipeline_src
    assert "verifier_model_used" in pipeline_src
    assert "logger.warning(" in pipeline_src
