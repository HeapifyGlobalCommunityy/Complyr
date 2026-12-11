from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.auth_cli import _key_state, _timestamp


def test_key_state_prioritizes_revocation_over_expiration():
    now = datetime.now(timezone.utc)
    key = SimpleNamespace(revoked_at=now, expires_at=now - timedelta(days=1))

    assert _key_state(key, now) == "revoked"


def test_key_state_reports_expired_and_active_keys():
    now = datetime.now(timezone.utc)

    assert _key_state(SimpleNamespace(revoked_at=None, expires_at=now - timedelta(seconds=1)), now) == "expired"
    assert _key_state(SimpleNamespace(revoked_at=None, expires_at=now + timedelta(days=1)), now) == "active"
    assert _key_state(SimpleNamespace(revoked_at=None, expires_at=None), now) == "active"


def test_timestamp_formats_missing_values_explicitly():
    assert _timestamp(None) == "-"
    value = datetime(2026, 12, 12, tzinfo=timezone.utc)
    assert _timestamp(value) == value.isoformat()
