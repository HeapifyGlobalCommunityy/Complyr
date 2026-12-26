"""PII-safe Slack & Microsoft Teams alert dispatcher for high-risk compliance events.

Design notes:
- Uses HTTPS webhooks allowlisted per provider (prevents SSRF).
- Uses Adaptive Card JSON for Microsoft Teams (replaces deprecated legacy connectors).
- Redacts all alert title/summary text through ``PIIRedactor`` so raw PII never
  leaks into chat channels.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.prag.redactor import PIIRedactor
from app.security import validate_source_url

logger = logging.getLogger(__name__)

SLACK_ALLOWED_DOMAINS = frozenset({"hooks.slack.com"})
TEAMS_ALLOWED_DOMAINS = frozenset({"webhook.office.com", "logic.azure.com", "powerplatform.com"})


@dataclass(frozen=True)
class ComplianceAlert:
    event_type: str
    tenant_id: str
    severity: str
    title: str
    summary: str
    deep_link: str | None = None
    correlation_id: str | None = None


class AlertChannel(Protocol):
    name: str
    def send(self, payload: dict[str, Any]) -> bool: ...


def build_slack_payload(alert: ComplianceAlert, redactor: PIIRedactor) -> dict[str, Any]:
    title = redactor.redact(alert.title).redacted_text
    summary = redactor.redact(alert.summary).redacted_text
    text = f"[{alert.severity}] {title}\nTenant: `{alert.tenant_id}` | Event: `{alert.event_type}`\n{summary}"
    if alert.deep_link:
        text += f"\n<{alert.deep_link}|Open in Complyr>"
    return {"text": text}


def build_teams_payload(alert: ComplianceAlert, redactor: PIIRedactor) -> dict[str, Any]:
    """Microsoft Teams Adaptive Card payload (compatible with Power Automate / Workflows)."""
    title = redactor.redact(alert.title).redacted_text
    summary = redactor.redact(alert.summary).redacted_text
    body: list[dict[str, Any]] = [
        {"type": "TextBlock", "size": "Medium", "weight": "Bolder", "text": f"[{alert.severity}] {title}"},
        {"type": "TextBlock", "text": f"Tenant: {alert.tenant_id} | Event: {alert.event_type}", "isSubtle": True},
        {"type": "TextBlock", "text": summary, "wrap": True},
    ]
    actions = []
    if alert.deep_link:
        actions.append({"type": "Action.OpenUrl", "title": "Open in Complyr", "url": alert.deep_link})
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": body,
                    "actions": actions,
                },
            }
        ],
    }


class WebhookAlertChannel:
    """Generic SSRF-guarded HTTPS webhook channel for Slack or Teams."""

    def __init__(
        self,
        *,
        name: str,
        webhook_url: str,
        allowed_domains: frozenset[str],
        payload_builder,
        redactor: PIIRedactor | None = None,
        client: httpx.Client | None = None,
        resolve_dns: bool = True,
    ):
        self.name = name
        self._url = validate_source_url(webhook_url, allowed_domains=allowed_domains, resolve_dns=resolve_dns)
        self._builder = payload_builder
        self._redactor = redactor or PIIRedactor.from_env()
        self._client = client

    def send_alert(self, alert: ComplianceAlert) -> bool:
        body = self._builder(alert, self._redactor)
        if self._client is not None:
            resp = self._client.post(self._url, json=body, follow_redirects=False)
            return 200 <= resp.status_code < 300
        with httpx.Client(timeout=httpx.Timeout(10, connect=5), follow_redirects=False) as client:
            resp = client.post(self._url, json=body)
            return 200 <= resp.status_code < 300


def create_slack_channel(webhook_url: str, *, redactor: PIIRedactor | None = None, client: httpx.Client | None = None, resolve_dns: bool = True) -> WebhookAlertChannel:
    return WebhookAlertChannel(
        name="slack",
        webhook_url=webhook_url,
        allowed_domains=SLACK_ALLOWED_DOMAINS,
        payload_builder=build_slack_payload,
        redactor=redactor,
        client=client,
        resolve_dns=resolve_dns,
    )


def create_teams_channel(webhook_url: str, *, redactor: PIIRedactor | None = None, client: httpx.Client | None = None, resolve_dns: bool = True) -> WebhookAlertChannel:
    return WebhookAlertChannel(
        name="teams",
        webhook_url=webhook_url,
        allowed_domains=TEAMS_ALLOWED_DOMAINS,
        payload_builder=build_teams_payload,
        redactor=redactor,
        client=client,
        resolve_dns=resolve_dns,
    )


class AlertDispatcher:
    """Fan-out dispatcher isolating per-channel failures."""

    def __init__(self, channels: list[WebhookAlertChannel] | None = None):
        self._channels = list(channels or [])

    def dispatch(self, alert: ComplianceAlert) -> dict[str, bool]:
        results: dict[str, bool] = {}
        for ch in self._channels:
            try:
                results[ch.name] = ch.send_alert(alert)
            except Exception as exc:
                logger.warning("Alert delivery failed on channel %s: %s", ch.name, exc)
                results[ch.name] = False
        return results
