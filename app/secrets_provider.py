"""Pluggable secrets provider supporting env vars, AWS Secrets Manager, and HashiCorp Vault.

Never logs secret values. Cloud SDKs (``boto3``) are imported lazily so local
development remains lightweight.
"""
from __future__ import annotations

import json
import os
from typing import Protocol


class SecretsProvider(Protocol):
    def get_secret(self, name: str, *, default: str | None = None) -> str: ...


class EnvSecretsProvider:
    """Default local provider reading secrets from process environment variables."""

    def get_secret(self, name: str, *, default: str | None = None) -> str:
        val = os.getenv(name)
        if val is None or val == "":
            if default is not None:
                return default
            raise KeyError(f"Secret '{name}' is not set in environment")
        return val


class AWSSecretsManagerProvider:
    """Fetch JSON or plaintext secrets from AWS Secrets Manager (India region default)."""

    def __init__(self, *, region: str = "ap-south-1", client=None) -> None:
        self.region = region
        if client is None:
            import boto3

            self._client = boto3.client("secretsmanager", region_name=region)
        else:
            self._client = client

    def get_secret(self, name: str, *, default: str | None = None) -> str:
        try:
            resp = self._client.get_secret_value(SecretId=name)
        except Exception:
            if default is not None:
                return default
            raise
        raw = resp.get("SecretString")
        if raw is None:
            if default is not None:
                return default
            raise KeyError(f"AWS secret '{name}' has no SecretString")
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and "value" in parsed:
                return str(parsed["value"])
        except ValueError:
            pass
        return str(raw)


class VaultKVProvider:
    """Read secrets from HashiCorp Vault KV v2 over HTTPS."""

    def __init__(
        self,
        vault_addr: str,
        token: str,
        *,
        mount: str = "secret",
        timeout: float = 5.0,
        transport=None,
    ) -> None:
        if not vault_addr or not vault_addr.startswith("https://"):
            raise ValueError("VAULT_ADDR must use https://")
        if not token:
            raise ValueError("VAULT_TOKEN is required")
        self.vault_addr = vault_addr.rstrip("/")
        self.token = token
        self.mount = mount.strip("/")
        self.timeout = timeout
        self._transport = transport

    def get_secret(self, name: str, *, default: str | None = None) -> str:
        import httpx

        url = f"{self.vault_addr}/v1/{self.mount}/data/{name.lstrip('/')}"
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                resp = client.get(url, headers={"X-Vault-Token": self.token})
                resp.raise_for_status()
                data = resp.json()["data"]["data"]
                if "value" in data:
                    return str(data["value"])
                return json.dumps(data)
        except Exception:
            if default is not None:
                return default
            raise


def build_secrets_provider() -> SecretsProvider:
    backend = os.getenv("SECRETS_BACKEND", "env").strip().lower()
    if backend == "aws":
        return AWSSecretsManagerProvider(region=os.getenv("AWS_REGION", "ap-south-1"))
    if backend == "vault":
        return VaultKVProvider(
            vault_addr=os.getenv("VAULT_ADDR", ""),
            token=os.getenv("VAULT_TOKEN", ""),
            mount=os.getenv("VAULT_KV_MOUNT", "secret"),
        )
    return EnvSecretsProvider()
