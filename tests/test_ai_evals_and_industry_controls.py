"""Tests for DLQ alerts, sanctions feeds, RLS migration, tracing, maker-checker, AI evals & PII red-teaming."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from app.alerts_dlq import ReliableAlertDispatcher
from app.evals.harness import GoldenCase, evaluate_predictions, red_team_pii_leaks
from app.kyc.sanctions_feed import match_sanctions_name, normalize_sanctions_batch
from app.maker_checker import MakerCheckerViolation, enforce_maker_checker
from app.observability import StructuredJSONFormatter, generate_traceparent, parse_traceparent
from app.prag.redactor import PIIRedactor


def test_reliable_alert_dispatcher_retries_then_dlq_and_escalates():
    escalated = []
    calls = 0

    def always_fail(channel, payload):
        nonlocal calls
        calls += 1
        raise RuntimeError("webhook timeout")

    d = ReliableAlertDispatcher(always_fail, max_attempts=3, base_backoff_seconds=1.0, escalation_handler=escalated.append)
    rec = d.dispatch("ALT-1", "slack", {"msg": "test"}, now=100.0)
    assert calls == 3
    assert rec.status == "DLQ"
    assert rec.escalated is True
    assert len(d.dlq) == 1
    assert len(escalated) == 1

    # Succeeds on 2nd attempt
    attempt = 0

    def flaky(channel, payload):
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            raise RuntimeError("transient")

    d2 = ReliableAlertDispatcher(flaky, max_attempts=3)
    rec2 = d2.dispatch("ALT-2", "teams", {"msg": "ok"})
    assert rec2.status == "DELIVERED" and rec2.attempts == 2


def test_sanctions_feed_normalization_and_alias_matching():
    snap = normalize_sanctions_batch(
        "OPENSANCTIONS",
        [{"id": "OS-1", "name": "Ravi Example", "aliases": ["R. Example"], "entity_type": "PERSON", "country": "in"}],
    )
    assert snap.entry_count == 1
    assert len(snap.snapshot_sha256) == 64
    assert len(match_sanctions_name("r. example", snap)) == 1
    assert match_sanctions_name("unknown person", snap) == []


def test_traceparent_and_structured_json_formatter():
    tp = generate_traceparent()
    tid, sid = parse_traceparent(tp)
    assert tid is not None and len(tid) == 32
    assert sid is not None and len(sid) == 16
    assert parse_traceparent("invalid") == (None, None)

    fmt = StructuredJSONFormatter()
    record = logging.LogRecord("complyr.api", logging.INFO, __file__, 1, "ok", (), None)
    record.request_id = "req_1"
    record.tenant_id = "acme"
    record.trace_id = tid
    parsed = json.loads(fmt.format(record))
    assert parsed["request_id"] == "req_1" and parsed["tenant_id"] == "acme" and parsed["trace_id"] == tid


def test_maker_checker_enforces_separation_and_high_risk_roles():
    with pytest.raises(MakerCheckerViolation, match="Self-approval"):
        enforce_maker_checker(maker_id="alice", checker_id="alice", checker_roles=["CHIEF_RISK_OFFICER"])

    with pytest.raises(MakerCheckerViolation, match="approved compliance reviewer"):
        enforce_maker_checker(maker_id="alice", checker_id="bob", checker_roles=["INTERNAL_AUDITOR"])

    with pytest.raises(MakerCheckerViolation, match="High-risk approvals"):
        enforce_maker_checker(maker_id="alice", checker_id="bob", checker_roles=["COMPLIANCE_MANAGER"], high_risk=True)

    enforce_maker_checker(maker_id="alice", checker_id="carol", checker_roles=["CHIEF_RISK_OFFICER"], high_risk=True)


def test_golden_ai_evals_and_pii_red_team():
    metrics = evaluate_predictions(
        [
            GoldenCase("C1", frozenset({"O1", "O2"}), frozenset({"O1", "O2", "O3"}), total_claims=4, grounded_claims=4),
            GoldenCase("C2", frozenset({"O4"}), frozenset({"O4"}), total_claims=2, grounded_claims=1),
        ]
    )
    assert metrics.recall == 1.0
    assert metrics.precision == 0.75
    assert metrics.citation_accuracy == round(5 / 6, 4)

    redactor = PIIRedactor(secret_key="test-secret-red-team")
    leaks = red_team_pii_leaks(
        redactor,
        [
            ("PAN is abcde1234f", "abcde1234f"),
            ("Call +91 98765 43210 now", "98765 43210"),
            ("Mail ravi@example.com", "ravi@example.com"),
            ("UPI ravi@okaxis", "ravi@okaxis"),
            ("IFSC hdfc0001234", "hdfc0001234"),
        ],
    )
    assert leaks == []


def test_rls_migration_and_backup_script_invariants():
    root = Path(__file__).resolve().parents[1]
    rls = (root / "alembic" / "versions" / "0012_postgres_rls_policies.py").read_text(encoding="utf-8")
    assert 'down_revision = "0011_atlas_intake"' in rls
    assert "ENABLE ROW LEVEL SECURITY" in rls
    assert "current_setting('app.tenant_id', true)" in rls

    backup = (root / "scripts" / "backup_and_verify.sh").read_text(encoding="utf-8")
    assert "pg_dump" in backup and "sha256sum" in backup and "pg_restore --list" in backup
