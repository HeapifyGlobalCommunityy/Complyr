from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.authorization import DEFAULT_READ_SCOPES
from app.auth import (
    authenticate_api_key,
    create_tenant_key,
    digest_key,
    link_tenant_to_applicability_profile,
    prepare_tenant_key_rotation,
    set_tenant_active,
)
from app.models import APIKey, TenantOrganization


class FakeSession:
    def __init__(self, tenant=None, api_key=None):
        self.tenant = tenant
        self.api_key = api_key
        self.added = []
        self.commit_count = 0

    def get(self, model, _key):
        return self.tenant if model is TenantOrganization else self.api_key

    def scalar(self, _statement):
        return self.api_key

    def add(self, value):
        self.added.append(value)
        if isinstance(value, TenantOrganization):
            self.tenant = value
        elif isinstance(value, APIKey):
            if value.permission is None:
                value.permission = "read_only"
            self.api_key = value

    def flush(self):
        if self.tenant is not None and self.tenant.is_active is None:
            self.tenant.is_active = True

    def commit(self):
        self.commit_count += 1


def make_key(raw_key, **overrides):
    values = {
        "id": raw_key[len("cmp_live_"):].split(".", 1)[0],
        "tenant_id": "nbfc-a",
        "name": "test key",
        "secret_hash": digest_key(raw_key),
        "created_by": None,
        "expires_at": None,
        "last_used_at": None,
        "revoked_at": None,
        "permission": "read_only",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_create_tenant_key_stores_only_digest_and_is_read_only():
    session = FakeSession()
    raw_key = create_tenant_key(
        session,
        tenant_id="nbfc-a",
        tenant_name="Example Finance Ltd",
        key_name="reporting integration",
    )

    key = session.api_key
    assert raw_key.startswith("cmp_live_")
    assert key.secret_hash == digest_key(raw_key)
    assert raw_key != key.secret_hash
    assert key.permission == "read_only"
    assert key.tenant_id == "nbfc-a"
    assert tuple(key.scopes) == DEFAULT_READ_SCOPES


def test_authentication_resolves_tenant_from_valid_key():
    raw_key = "cmp_live_abc123.secret-value"
    session = FakeSession(
        tenant=SimpleNamespace(id="nbfc-a", is_active=True),
        api_key=make_key(raw_key),
    )

    principal = authenticate_api_key(session, raw_key)

    assert principal is not None
    assert principal.tenant_id == "nbfc-a"
    assert principal.permission == "read_only"
    assert principal.applicability_company_id is None
    assert principal.scopes == DEFAULT_READ_SCOPES
    assert session.api_key.last_used_at is not None
    assert session.api_key.last_used_at.tzinfo is not None


def test_create_key_stores_explicit_profile_mapping_and_scopes():
    session = FakeSession()
    raw_key = create_tenant_key(
        session,
        tenant_id="auth-tenant-a",
        tenant_name="Example Finance Ltd",
        key_name="applicability integration",
        applicability_company_id="profile-novafin",
        scopes=["applicability:read", "applicability:write"],
    )

    principal = authenticate_api_key(session, raw_key)

    assert session.tenant.applicability_company_id == "profile-novafin"
    assert principal.applicability_company_id == "profile-novafin"
    assert principal.scopes == ("applicability:read", "applicability:write")
    assert principal.permission == "scoped"


def test_existing_tenant_cannot_be_silently_remapped():
    session = FakeSession(tenant=SimpleNamespace(
        id="auth-tenant-a", name="Example Finance Ltd", is_active=True,
        applicability_company_id="profile-a",
    ))

    with pytest.raises(ValueError, match="already linked"):
        create_tenant_key(
            session,
            tenant_id="auth-tenant-a",
            tenant_name="Example Finance Ltd",
            key_name="wrong-profile",
            applicability_company_id="profile-b",
        )


def test_operator_can_explicitly_link_existing_tenant_to_another_profile():
    tenant = SimpleNamespace(
        id="auth-tenant-a",
        name="Example Finance Ltd",
        is_active=True,
        applicability_company_id="auth-tenant-a",
    )
    session = FakeSession(tenant=tenant)

    link_tenant_to_applicability_profile(
        session,
        tenant_id="auth-tenant-a",
        applicability_company_id="profile-novafin",
    )

    assert tenant.applicability_company_id == "profile-novafin"


def test_create_key_rejects_unknown_scope():
    with pytest.raises(ValueError, match="Unknown API key scope"):
        create_tenant_key(
            FakeSession(),
            tenant_id="nbfc-a",
            tenant_name="Example Finance Ltd",
            key_name="invalid-scope",
            scopes=["superuser"],
        )


def test_authentication_rejects_tampered_expired_revoked_and_inactive_keys():
    raw_key = "cmp_live_abc123.secret-value"
    cases = [
        (make_key(raw_key), SimpleNamespace(id="nbfc-a", is_active=True), raw_key + "x"),
        (make_key(raw_key, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)), SimpleNamespace(id="nbfc-a", is_active=True), raw_key),
        (make_key(raw_key, revoked_at=datetime.now(timezone.utc)), SimpleNamespace(id="nbfc-a", is_active=True), raw_key),
        (make_key(raw_key), SimpleNamespace(id="nbfc-a", is_active=False), raw_key),
    ]

    for api_key, tenant, supplied_key in cases:
        assert authenticate_api_key(FakeSession(tenant=tenant, api_key=api_key), supplied_key) is None


def test_rejected_authentication_does_not_change_last_used_timestamp():
    raw_key = "cmp_live_abc123.secret-value"
    previously_used = datetime(2026, 1, 1, tzinfo=timezone.utc)
    api_key = make_key(raw_key, last_used_at=previously_used)

    assert authenticate_api_key(
        FakeSession(tenant=SimpleNamespace(id="nbfc-a", is_active=True), api_key=api_key),
        raw_key + "-tampered",
    ) is None
    assert api_key.last_used_at == previously_used


def test_rotation_preserves_tenant_mapping_and_scopes_until_old_key_is_revoked():
    old_key = make_key(
        "cmp_live_old.secret",
        id="old-key",
        tenant_id="tenant-a",
        name="old integration",
        scopes=["documents:read", "applicability:read"],
    )
    tenant = SimpleNamespace(
        id="tenant-a", name="Example Finance Ltd", is_active=True,
        applicability_company_id="profile-a",
    )
    session = FakeSession(tenant=tenant, api_key=old_key)

    new_secret, original_key = prepare_tenant_key_rotation(
        session,
        key_id="old-key",
        replacement_name="new integration",
        created_by="operator-1",
    )

    new_key = session.api_key
    assert new_secret.startswith("cmp_live_")
    assert new_key.tenant_id == "tenant-a"
    assert new_key.scopes == ["applicability:read", "documents:read"]
    assert tenant.applicability_company_id == "profile-a"
    assert original_key is old_key
    assert old_key.revoked_at is None
    assert session.commit_count == 1


def test_rotation_rejects_already_revoked_key():
    old_key = make_key("cmp_live_old.secret", revoked_at=datetime.now(timezone.utc))
    session = FakeSession(tenant=SimpleNamespace(id="nbfc-a", name="Example", is_active=True), api_key=old_key)

    with pytest.raises(ValueError, match="already revoked"):
        prepare_tenant_key_rotation(session, key_id=old_key.id, replacement_name="replacement")


def test_deactivating_tenant_suspends_all_keys_and_reactivation_restores_them():
    raw_key = "cmp_live_abc123.secret-value"
    tenant = SimpleNamespace(id="nbfc-a", is_active=True, applicability_company_id=None)
    api_key = make_key(raw_key)
    session = FakeSession(tenant=tenant, api_key=api_key)

    set_tenant_active(session, tenant_id="nbfc-a", is_active=False)
    assert authenticate_api_key(session, raw_key) is None
    assert api_key.revoked_at is None

    set_tenant_active(session, tenant_id="nbfc-a", is_active=True)
    assert authenticate_api_key(session, raw_key) is not None
    assert api_key.revoked_at is None
    # Two status transitions plus the successful authentication usage timestamp.
    assert session.commit_count == 3


def test_tenant_activation_control_rejects_unknown_tenant():
    with pytest.raises(ValueError, match="Tenant not found"):
        set_tenant_active(FakeSession(), tenant_id="missing", is_active=False)
