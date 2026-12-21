"""Tests for Prometheus metrics, Secrets Manager/Vault adapter, Terraform IaC & lock script."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.metrics import MetricsRegistry
from app.secrets_provider import (
    AWSSecretsManagerProvider,
    EnvSecretsProvider,
    VaultKVProvider,
)


def test_metrics_registry_normalizes_paths_and_renders_prometheus():
    reg = MetricsRegistry()
    reg.observe_request("GET", "/v1/vendors/VND-12345/risk", 200, 0.042)
    reg.observe_request("POST", "/v1/exports", 201, 0.120)
    text = reg.render_prometheus()
    assert "# TYPE complyr_http_requests_total counter" in text
    assert 'path="/v1/vendors/:id/risk",status="200"' in text
    assert 'complyr_http_request_duration_seconds_count{method="POST",path="/v1/exports"} 1' in text


def test_env_and_aws_and_vault_secrets_providers(monkeypatch):
    monkeypatch.setenv("TEST_SECRET_KEY", "s3cr3t")
    env = EnvSecretsProvider()
    assert env.get_secret("TEST_SECRET_KEY") == "s3cr3t"
    assert env.get_secret("MISSING_KEY", default="fallback") == "fallback"
    with pytest.raises(KeyError):
        env.get_secret("MISSING_KEY")

    class FakeSM:
        def get_secret_value(self, SecretId: str):
            return {"SecretString": json.dumps({"value": f"aws-{SecretId}"})}

    aws = AWSSecretsManagerProvider(region="ap-south-1", client=FakeSM())
    assert aws.get_secret("complyr/prod/prag") == "aws-complyr/prod/prag"

    with pytest.raises(ValueError, match="https://"):
        VaultKVProvider("http://vault.internal", "tok")

    def vault_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-vault-token"] == "tok"
        return httpx.Response(200, json={"data": {"data": {"value": "vault-secret"}}})

    vault = VaultKVProvider("https://vault.internal", "tok", transport=httpx.MockTransport(vault_handler))
    assert vault.get_secret("complyr/db") == "vault-secret"


def test_terraform_observability_and_lock_script_invariants():
    root = Path(__file__).resolve().parents[1]
    tf_main = (root / "deploy" / "terraform" / "main.tf").read_text(encoding="utf-8")
    tf_vars = (root / "deploy" / "terraform" / "variables.tf").read_text(encoding="utf-8")
    assert "object_lock_enabled = true" in tf_main
    assert 'mode  = "COMPLIANCE"' in tf_main
    assert "aws_cloudwatch_log_group" in tf_main
    assert "aws_secretsmanager_secret" in tf_main
    assert "ap-south-1" in tf_vars and "ap-south-2" in tf_vars
    assert "180" in tf_vars

    prom = (root / "deploy" / "observability" / "prometheus.yml").read_text(encoding="utf-8")
    alerts = (root / "deploy" / "observability" / "alerts.yml").read_text(encoding="utf-8")
    assert "metrics_path: /metrics" in prom
    assert "ComplyrHigh5xxRate" in alerts and "ComplyrAPIDown" in alerts

    lock_sh = (root / "scripts" / "lock_deps.sh").read_text(encoding="utf-8")
    assert "pip-compile" in lock_sh and "--generate-hashes" in lock_sh and "pip-audit" in lock_sh
