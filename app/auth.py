"""API-key creation and authentication helpers for the unified API."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authorization import DEFAULT_READ_SCOPES, SCOPE_CATALOG
from app.models import APIKey, TenantOrganization


KEY_PREFIX = "cmp_live_"


@dataclass(frozen=True)
class AuthenticatedAPIKey:
    key_id: str
    tenant_id: str
    applicability_company_id: str | None
    permission: str
    scopes: tuple[str, ...]


def digest_key(raw_key: str) -> str:
    # Keys contain 256 bits of random secret material, so a fast digest is safe
    # against guessing and allows verification without storing the credential.
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def link_tenant_to_applicability_profile(
    session: Session,
    *,
    tenant_id: str,
    applicability_company_id: str,
) -> None:
    applicability_company_id = applicability_company_id.strip()
    if not applicability_company_id:
        raise ValueError("Applicability company ID cannot be empty")
    tenant = session.get(TenantOrganization, tenant_id)
    if tenant is None:
        raise ValueError("Tenant not found")
    if not tenant.is_active:
        raise ValueError("Tenant is inactive")
    linked_tenant_id = session.scalar(
        select(TenantOrganization.id).where(
            TenantOrganization.applicability_company_id == applicability_company_id,
            TenantOrganization.id != tenant_id,
        )
    )
    if linked_tenant_id is not None:
        raise ValueError("Applicability profile is already linked to another tenant")
    tenant.applicability_company_id = applicability_company_id
    session.commit()


def set_tenant_active(session: Session, *, tenant_id: str, is_active: bool) -> TenantOrganization:
    """Enable or suspend a tenant without changing or revoking its API keys."""
    tenant = session.get(TenantOrganization, tenant_id)
    if tenant is None:
        raise ValueError("Tenant not found")
    if tenant.is_active != is_active:
        tenant.is_active = is_active
        session.commit()
    return tenant


def create_tenant_key(
    session: Session,
    *,
    tenant_id: str,
    tenant_name: str,
    key_name: str,
    registration_number: str | None = None,
    expires_at: datetime | None = None,
    created_by: str | None = None,
    scopes: list[str] | tuple[str, ...] | None = None,
    applicability_company_id: str | None = None,
    commit: bool = True,
) -> str:
    if applicability_company_id is not None:
        applicability_company_id = applicability_company_id.strip()
        if not applicability_company_id:
            raise ValueError("Applicability company ID cannot be empty")
    selected_scopes = tuple(sorted(set(scopes if scopes is not None else DEFAULT_READ_SCOPES)))
    unknown_scopes = set(selected_scopes) - SCOPE_CATALOG
    if unknown_scopes:
        raise ValueError(f"Unknown API key scope(s): {', '.join(sorted(unknown_scopes))}")

    tenant = session.get(TenantOrganization, tenant_id)
    if tenant is None:
        tenant = TenantOrganization(
            id=tenant_id,
            name=tenant_name,
            registration_number=registration_number,
            applicability_company_id=applicability_company_id,
        )
        session.add(tenant)
        session.flush()
    elif not tenant.is_active:
        raise ValueError("Tenant is inactive")
    elif applicability_company_id is not None:
        current_profile_id = getattr(tenant, "applicability_company_id", None)
        if current_profile_id not in (None, applicability_company_id):
            raise ValueError("Tenant is already linked to a different Applicability profile")
        tenant.applicability_company_id = applicability_company_id

    key_id = secrets.token_hex(8)
    raw_key = f"{KEY_PREFIX}{key_id}.{secrets.token_urlsafe(32)}"
    session.add(APIKey(
        id=key_id,
        tenant_id=tenant.id,
        name=key_name,
        secret_hash=digest_key(raw_key),
        created_by=created_by,
        expires_at=expires_at,
        permission="scoped" if any(scope.endswith(":write") for scope in selected_scopes) else "read_only",
        scopes=list(selected_scopes),
    ))
    if commit:
        session.commit()
    return raw_key


def prepare_tenant_key_rotation(
    session: Session,
    *,
    key_id: str,
    replacement_name: str,
    created_by: str | None = None,
    expires_at: datetime | None = None,
) -> tuple[str, APIKey]:
    """Create a same-tenant replacement while leaving the old key usable."""
    old_key = session.get(APIKey, key_id)
    if old_key is None:
        raise ValueError("API key not found")
    if old_key.revoked_at is not None:
        raise ValueError("API key is already revoked")
    tenant = session.get(TenantOrganization, old_key.tenant_id)
    if tenant is None or not tenant.is_active:
        raise ValueError("Tenant is missing or inactive")

    raw_key = create_tenant_key(
        session,
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        key_name=replacement_name,
        created_by=created_by,
        expires_at=expires_at,
        scopes=getattr(old_key, "scopes", None),
        applicability_company_id=getattr(tenant, "applicability_company_id", None),
        commit=False,
    )
    session.commit()
    return raw_key, old_key


def authenticate_api_key(session: Session, raw_key: str) -> AuthenticatedAPIKey | None:
    if not raw_key.startswith(KEY_PREFIX) or "." not in raw_key:
        return None
    key_id, _secret = raw_key[len(KEY_PREFIX):].split(".", 1)
    if not key_id or not _secret:
        return None

    api_key = session.scalar(select(APIKey).where(APIKey.id == key_id))
    if api_key is None or api_key.revoked_at is not None:
        return None
    if api_key.expires_at is not None and api_key.expires_at <= datetime.now(timezone.utc):
        return None
    if not hmac.compare_digest(digest_key(raw_key), api_key.secret_hash):
        return None

    tenant = session.get(TenantOrganization, api_key.tenant_id)
    if tenant is None or not tenant.is_active:
        return None
    api_key.last_used_at = datetime.now(timezone.utc)
    session.commit()
    stored_scopes = getattr(api_key, "scopes", None)
    scopes = tuple(DEFAULT_READ_SCOPES if stored_scopes is None else stored_scopes)
    return AuthenticatedAPIKey(
        api_key.id,
        tenant.id,
        getattr(tenant, "applicability_company_id", None),
        api_key.permission,
        scopes,
    )
