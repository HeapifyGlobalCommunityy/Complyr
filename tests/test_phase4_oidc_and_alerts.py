"""Phase 4 tests: OIDC + MFA human RBAC and PII-safe Slack/Teams alert dispatcher."""
from __future__ import annotations

import json
import time

import httpx
import pytest

from app.alerts import (
    AlertDispatcher,
    ComplianceAlert,
    create_slack_channel,
    create_teams_channel,
)
from app.oidc_auth import OIDCAuthError, OIDCConfig, build_oidc_principal, map_roles_to_scopes
from app.prag.redactor import PIIRedactor


def _config(require_mfa: bool = True) -> OIDCConfig:
    return OIDCConfig(
        issuer="https://idp.acme.example",
        audience="complyr-api",
        require_mfa=require_mfa,
    )


def _valid_claims(**overrides):
    base = {
        "iss": "https://idp.acme.example",
        "aud": "complyr-api",
        "exp": int(time.time()) + 3600,
        "sub": "usr_123",
        "email": "cro@acme.in",
        "tenant_id": "acme",
        "roles": ["CHIEF_RISK_OFFICER"],
        "amr": ["pwd", "totp"],
    }
    base.update(overrides)
    return base


def test_oidc_principal_valid_with_mfa_and_rbac():
    principal = build_oidc_principal(_valid_claims(), _config(require_mfa=True))
    assert principal.tenant_id == "acme"
    assert principal.mfa_verified is True
    assert "remediation:write" in principal.scopes
    assert "orchestration:write" in principal.scopes
    assert "ingestion:write" not in principal.scopes  # only PLATFORM_ADMIN


def test_oidc_rejects_missing_mfa_bad_issuer_expired_and_missing_tenant():
    with pytest.raises(OIDCAuthError, match="MFA"):
        build_oidc_principal(_valid_claims(amr=["pwd"]), _config(require_mfa=True))
    with pytest.raises(OIDCAuthError, match="issuer"):
        build_oidc_principal(_valid_claims(iss="https://evil.example"), _config())
    with pytest.raises(OIDCAuthError, match="audience"):
        build_oidc_principal(_valid_claims(aud="other-app"), _config())
    with pytest.raises(OIDCAuthError, match="expired"):
        build_oidc_principal(_valid_claims(exp=int(time.time()) - 10), _config())
    with pytest.raises(OIDCAuthError, match="tenant_id"):
        build_oidc_principal(_valid_claims(tenant_id=""), _config())


def test_role_to_scope_least_privilege():
    auditor = map_roles_to_scopes(["INTERNAL_AUDITOR"])
    assert all(s.endswith(":read") for s in auditor)
    assert map_roles_to_scopes(["UNKNOWN_ROLE"]) == frozenset()


def test_alert_channels_block_ssrf_and_redact_pii():
    with pytest.raises(ValueError, match="allowlist"):
        create_slack_channel("https://evil.example/hook", resolve_dns=False)
    with pytest.raises(ValueError, match="HTTPS"):
        create_teams_channel("http://webhook.office.com/hook", resolve_dns=False)

    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, text="ok")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    redactor = PIIRedactor(secret_key="alert-test-key")
    slack = create_slack_channel("https://hooks.slack.com/services/T0/B0/X", redactor=redactor, client=client, resolve_dns=False)
    teams = create_teams_channel("https://outlook.webhook.office.com/webhookb2/abc", redactor=redactor, client=client, resolve_dns=False)

    alert = ComplianceAlert(
        event_type="HIGH_RISK_CHANGE",
        tenant_id="acme",
        severity="HIGH",
        title="LSP gap for owner PAN ABCDE1234F",
        summary="Contact rajesh@acme.in phone 9876543210 immediately.",
        deep_link="https://console.complyr.in/reviews/REM-1",
    )
    results = AlertDispatcher([slack, teams]).dispatch(alert)
    assert results == {"slack": True, "teams": True}
    assert len(captured) == 2
    serialized = json.dumps(captured)
    for leaked in ("ABCDE1234F", "rajesh@acme.in", "9876543210"):
        assert leaked not in serialized
