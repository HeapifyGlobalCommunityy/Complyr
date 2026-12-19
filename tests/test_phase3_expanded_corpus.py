"""Phase 3 tests: Expanded Regulatory Corpus registry, per-source SSRF allowlists & classification."""
from __future__ import annotations

import pytest

from app.security import validate_rbi_url, validate_source_url
from app.sources import (
    REGULATORY_SOURCES,
    classify_document_kind,
    get_enabled_sources,
    get_source_by_name,
)


def test_all_registered_sources_pass_own_https_allowlist():
    assert len(REGULATORY_SOURCES) >= 12
    names = [s.name for s in REGULATORY_SOURCES]
    assert len(names) == len(set(names)), "Source names must be unique"

    authorities = {s.authority for s in REGULATORY_SOURCES}
    assert {"RBI", "FIU-IND", "MEITY", "FATF", "MCA", "SEBI"} <= authorities

    for src in REGULATORY_SOURCES:
        assert src.url.startswith("https://")
        assert validate_source_url(src.url, allowed_domains=src.allowed_domains, resolve_dns=False)


def test_cross_domain_spoofing_blocked_per_source():
    sebi = get_source_by_name("sebi_circulars")
    assert sebi is not None
    with pytest.raises(ValueError, match="allowlist"):
        validate_source_url("https://sebi.gov.in.evil.example/fake.pdf", allowed_domains=sebi.allowed_domains, resolve_dns=False)
    with pytest.raises(ValueError, match="allowlist"):
        validate_source_url("https://rbi.org.in/doc.pdf", allowed_domains=sebi.allowed_domains, resolve_dns=False)
    # Existing RBI helper stays strict to rbi.org.in only
    with pytest.raises(ValueError, match="allowlist"):
        validate_rbi_url("https://www.sebi.gov.in/circular.pdf", resolve_dns=False)


def test_default_enabled_sources_and_draft_flag():
    enabled = get_enabled_sources()
    assert all(s.authority == "RBI" for s in enabled)
    draft = get_source_by_name("rbi_draft_directions")
    assert draft is not None and draft.is_draft is True and draft.enabled is False


def test_classify_document_kind():
    assert classify_document_kind("Draft Guidelines on Digital Lending") == ("draft", True)
    assert classify_document_kind("Consultation Paper on AI Governance") == ("draft", True)
    assert classify_document_kind("Frequently Asked Questions on KYC") == ("faq", False)
    assert classify_document_kind("Press Release: Monetary Policy") == ("press_release", False)
    assert classify_document_kind("Master Direction - NBFC Scale Based Regulation") == ("direction", False)
    assert classify_document_kind("Circular on Fair Practices") == ("circular", False)
