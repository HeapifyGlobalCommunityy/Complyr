from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.auth import authenticate_api_key, create_tenant_key, digest_key
from app.models import APIKey, TenantOrganization


class FakeSession:
    def __init__(self, tenant=None, api_key=None):
        self.tenant = tenant
        self.api_key = api_key
        self.added = []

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
        pass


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
