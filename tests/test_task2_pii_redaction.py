"""Task 2 tests: fail-closed secret, Verhoeff Aadhaar, dot/phone/account formats, pass-through audit."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.prag.redactor import PIIRedactor, get_redaction_secret, is_valid_verhoeff


def test_default_secret_key_removed_and_env_required(monkeypatch):
    src = (Path(__file__).resolve().parents[1] / "app" / "prag" / "redactor.py").read_text(encoding="utf-8")
    assert "complyr-prag-default-key" not in src

    with pytest.raises(TypeError):
        PIIRedactor()  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        PIIRedactor("")
    with pytest.raises(ValueError):
        PIIRedactor("   ")

    monkeypatch.delenv("PRAG_REDACTION_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="PRAG_REDACTION_SECRET"):
        get_redaction_secret()
    with pytest.raises(RuntimeError, match="PRAG_REDACTION_SECRET"):
        PIIRedactor.from_env()

    monkeypatch.setenv("PRAG_REDACTION_SECRET", "synthetic-env-secret-key")
    red = PIIRedactor.from_env()
    assert red.redact("PAN ABCDE1234F").counts.get("PAN") == 1


def test_verhoeff_aadhaar_valid_and_dot_separated():
    assert is_valid_verhoeff("234567890124") is True
    assert is_valid_verhoeff("999988887779") is True
    assert is_valid_verhoeff("234567890123") is False

    red = PIIRedactor(secret_key="synthetic-task2-key")
    sample = (
        "plain 234567890124 spaced 2345 6789 0124 "
        "hyphen 2345-6789-0124 dot 9999.8888.7779"
    )
    res = red.redact(sample)
    for raw in ("234567890124", "2345 6789 0124", "2345-6789-0124", "9999.8888.7779"):
        assert raw not in res.redacted_text
    assert res.counts.get("AADHAAR") == 4


def test_invalid_verhoeff_12digit_sensitive_context_still_redacted():
    red = PIIRedactor(secret_key="synthetic-task2-key")
    # Invalid Verhoeff checksum in sensitive contexts -> MUST STILL BE REDACTED (never leak!)
    sensitive = "loan id: 234567890123 and customer ref 234567890123"
    res = red.redact(sensitive)
    assert "234567890123" not in res.redacted_text
    assert res.counts.get("ACCOUNT_ID") == 2

    # Non-sensitive invalid 12-digit string is NOT falsely classified as Aadhaar
    non_sensitive = "batch marker 234567890123 completed"
    res2 = red.redact(non_sensitive)
    assert "234567890123" in res2.redacted_text
    assert res2.counts.get("AADHAAR", 0) == 0


def test_oddly_grouped_phones_and_account_number_is_phrasing():
    red = PIIRedactor(secret_key="synthetic-task2-key")
    sample = (
        "phones: +91-987-654-3210, 987 654 3210, 9876-543-210, (0)98765 43210, +91 98 76 54 32 10. "
        "account number is 123456789012; acct no is 9876-5432-1098; a/c number: 1234.5678.9012."
    )
    res = red.redact(sample)
    for leaked in (
        "987-654-3210",
        "987 654 3210",
        "9876-543-210",
        "98765 43210",
        "98 76 54 32 10",
        "123456789012",
        "9876-5432-1098",
        "1234.5678.9012",
    ):
        assert leaked not in res.redacted_text
    assert res.counts.get("PHONE") == 5
    assert res.counts.get("BANK_ACCOUNT") == 3


def test_names_pass_through_and_dob_context_redacted_without_touching_regulatory_dates():
    red = PIIRedactor(secret_key="synthetic-task2-key")
    # Names still pass through when NER is disabled; explicit DOB context is now redacted!
    sample = (
        "Applicant Aarav Sharma, DOB 14/05/1991, born on 1991-05-14, date of birth: 14 May 1991. "
        "Effective date: 01/04/2026; deadline 2026-11-30."
    )
    res = red.redact(sample)
    assert "Aarav Sharma" in res.redacted_text
    for dob in ("14/05/1991", "1991-05-14", "14 May 1991"):
        assert dob not in res.redacted_text
    assert res.counts.get("DOB") == 3
    # Regulatory dates MUST remain untouched
    assert "01/04/2026" in res.redacted_text
    assert "2026-11-30" in res.redacted_text
    assert res.ner_enabled is False
