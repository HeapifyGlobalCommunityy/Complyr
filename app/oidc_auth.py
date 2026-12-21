"""Provider-agnostic OIDC + MFA human authentication and role-to-scope RBAC mapping.

Works alongside tenant-bound API keys (machine-to-machine) without breaking any
existing routes. In production, verify JWT signatures against your IdP's JWKS
using ``authlib`` (Keycloak, Auth0, Entra ID, Google Workspace) and pass the
verified claims into ``build_oidc_principal``.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

from app.authorization import DEFAULT_READ_SCOPES, SCOPE_CATALOG

MFA_AMR_VALUES: frozenset[str] = frozenset({
    "mfa", "otp", "totp", "webauthn", "hwk", "swk", "sms", "push", "kba",
})

# Explicit human RBAC matrix mapped to existing Complyr API scopes.
ROLE_SCOPES: dict[str, frozenset[str]] = {
    "INTERNAL_AUDITOR": frozenset(DEFAULT_READ_SCOPES),
    "COMPLIANCE_ANALYST": frozenset(DEFAULT_READ_SCOPES) | {
        "diff:write", "verification:write", "prag:write",
    },
    "COMPLIANCE_MANAGER": frozenset(DEFAULT_READ_SCOPES) | {
        "diff:write", "verification:write", "prag:write",
        "applicability:write", "remediation:write", "exports:write",
    },
    "CHIEF_RISK_OFFICER": frozenset(DEFAULT_READ_SCOPES) | {
        "diff:write", "verification:write", "prag:write",
        "applicability:write", "remediation:write", "exports:write",
        "orchestration:write", "graph:write",
    },
    "GENERAL_COUNSEL": frozenset(DEFAULT_READ_SCOPES) | {
        "diff:write", "verification:write", "prag:write",
        "applicability:write", "remediation:write", "exports:write",
        "orchestration:write", "graph:write",
    },
    "HEAD_OF_COMPLIANCE": frozenset(DEFAULT_READ_SCOPES) | {
        "diff:write", "verification:write", "prag:write",
        "applicability:write", "remediation:write", "exports:write",
        "orchestration:write", "graph:write",
    },
    "PLATFORM_ADMIN": SCOPE_CATALOG,
}


@dataclass(frozen=True)
class OIDCConfig:
    issuer: str
    audience: str
    require_mfa: bool = True
    mfa_acr_values: frozenset[str] = frozenset({"urn:complyr:loa:mfa", "mfa"})
    tenant_claim: str = "tenant_id"
    roles_claim: str = "roles"

    @classmethod
    def from_env(cls) -> "OIDCConfig":
        return cls(
            issuer=os.getenv("OIDC_ISSUER", "").strip(),
            audience=os.getenv("OIDC_AUDIENCE", "").strip(),
            require_mfa=os.getenv("OIDC_REQUIRE_MFA", "true").strip().lower() == "true",
        )


@dataclass(frozen=True)
class OIDCPrincipal:
    subject: str
    email: str | None
    tenant_id: str
    roles: frozenset[str]
    scopes: frozenset[str]
    mfa_verified: bool
    amr: tuple[str, ...] = field(default_factory=tuple)


class OIDCAuthError(PermissionError):
    """Raised when OIDC claims fail validation, tenant binding, or MFA policy."""


def verify_mfa_claims(claims: dict[str, Any], *, allowed_acr_values: frozenset[str]) -> tuple[bool, tuple[str, ...]]:
    """Return ``(mfa_verified, amr_tuple)`` by inspecting OIDC ``amr`` and ``acr`` claims."""
    raw_amr = claims.get("amr") or []
    amr_values = tuple(str(v).strip().lower() for v in raw_amr if str(v).strip())
    if any(v in MFA_AMR_VALUES for v in amr_values):
        return True, amr_values
    acr = str(claims.get("acr") or "").strip().lower()
    if acr and acr in {v.lower() for v in allowed_acr_values}:
        return True, amr_values
    return False, amr_values


def map_roles_to_scopes(roles: list[str] | set[str] | frozenset[str]) -> frozenset[str]:
    """Compute least-privilege union of scopes for known human roles; unknown roles grant nothing."""
    granted: set[str] = set()
    for role in roles:
        key = str(role).strip().upper()
        granted.update(ROLE_SCOPES.get(key, frozenset()))
    return frozenset(granted)


def build_oidc_principal(
    claims: dict[str, Any],
    config: OIDCConfig,
    *,
    now_ts: int | None = None,
) -> OIDCPrincipal:
    """Validate verified OIDC ID/access-token claims and return an ``OIDCPrincipal``."""
    now = int(time.time()) if now_ts is None else now_ts

    if not config.issuer or claims.get("iss") != config.issuer:
        raise OIDCAuthError("Invalid OIDC issuer")

    aud = claims.get("aud")
    aud_list = [aud] if isinstance(aud, str) else list(aud or [])
    if not config.audience or config.audience not in aud_list:
        raise OIDCAuthError("Invalid OIDC audience")

    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or exp <= now:
        raise OIDCAuthError("OIDC token is expired")

    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise OIDCAuthError("OIDC token missing subject")

    tenant_id = str(claims.get(config.tenant_claim) or "").strip()
    if not tenant_id:
        raise OIDCAuthError("OIDC token missing tenant_id claim")

    mfa_verified, amr = verify_mfa_claims(claims, allowed_acr_values=config.mfa_acr_values)
    if config.require_mfa and not mfa_verified:
        raise OIDCAuthError("MFA is required for human Console access")

    raw_roles = claims.get(config.roles_claim) or []
    roles = frozenset(str(r).strip().upper() for r in raw_roles if str(r).strip())
    scopes = map_roles_to_scopes(roles)

    return OIDCPrincipal(
        subject=sub,
        email=str(claims["email"]).strip() if claims.get("email") else None,
        tenant_id=tenant_id,
        roles=roles,
        scopes=scopes,
        mfa_verified=mfa_verified,
        amr=amr,
    )


class JWKSClient:
    """Minimal TTL-cached JWKS fetcher for Keycloak / Auth0 / Entra ID / Google."""

    def __init__(self, jwks_url: str, *, ttl_seconds: int = 3600, timeout: float = 5.0, transport=None) -> None:
        if not jwks_url or not jwks_url.startswith("https://"):
            raise ValueError("jwks_url must use https://")
        self.jwks_url = jwks_url
        self.ttl_seconds = ttl_seconds
        self.timeout = timeout
        self._transport = transport
        self._cached_jwks: dict[str, Any] | None = None
        self._expires_at: float = 0.0

    def get_jwks(self, *, force_refresh: bool = False) -> dict[str, Any]:
        now = time.time()
        if not force_refresh and self._cached_jwks is not None and now < self._expires_at:
            return self._cached_jwks
        import httpx

        with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
            resp = client.get(self.jwks_url)
            resp.raise_for_status()
            data = resp.json()
        if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            raise OIDCAuthError("Invalid JWKS payload from identity provider")
        self._cached_jwks = data
        self._expires_at = now + self.ttl_seconds
        return data


def verify_oidc_jwt(
    token: str,
    config: OIDCConfig,
    jwks_client: JWKSClient,
    *,
    algorithms: tuple[str, ...] = ("RS256", "ES256"),
) -> OIDCPrincipal:
    """Verify a raw JWT against the IdP JWKS and validate tenant + MFA claims.

    Requires optional ``authlib`` package (not required for API-key-only deployments).
    """
    if not token or not token.strip():
        raise OIDCAuthError("Missing OIDC bearer token")
    try:
        from authlib.jose import jwt as jose_jwt
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "OIDC JWT signature verification requires 'authlib'. Install it when enabling live SSO."
        ) from exc

    jwks = jwks_client.get_jwks()
    try:
        claims = jose_jwt.decode(token.strip(), jwks)
        alg = (getattr(claims, "header", None) or {}).get("alg")
        if alg not in algorithms:
            raise OIDCAuthError(f"Unsupported JWT signing algorithm: {alg}")
        claims.validate()
    except OIDCAuthError:
        raise
    except Exception as exc:
        raise OIDCAuthError(f"OIDC JWT verification failed: {exc}") from exc
    return build_oidc_principal(dict(claims), config)
