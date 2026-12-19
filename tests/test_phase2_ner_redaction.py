"""Phase 2 tests: Combined Regex + Presidio NER PII Redaction."""
from __future__ import annotations

from dataclasses import dataclass

from app.prag.ner import NERSpan, PresidioNERBackend, filter_and_sort_spans
from app.prag.redactor import PIIRedactor


class FakeNERBackend:
    name = "fake-ner"

    def __init__(self, targets: list[tuple[str, str, float]]):
        self._targets = targets  # (substring, entity_type, score)

    def detect(self, text: str, *, min_score: float = 0.55) -> list[NERSpan]:
        spans = []
        for sub, etype, score in self._targets:
            idx = text.find(sub)
            if idx >= 0:
                spans.append(NERSpan(entity_type=etype, start=idx, end=idx + len(sub), score=score))
        return spans


class FailingNERBackend:
    name = "failing-ner"

    def detect(self, text: str, *, min_score: float = 0.55) -> list[NERSpan]:
        raise RuntimeError("model unavailable")


def test_combined_regex_and_ner_redaction_preserves_legal_terms():
    ner = FakeNERBackend([
        ("Ramesh Sharma", "PERSON", 0.91),
        ("42 MG Road, Indiranagar", "LOCATION", 0.85),
        ("Reserve Bank of India", "PERSON", 0.99),  # false positive -> allowlisted!
        ("Mumbai", "LOCATION", 0.95),               # allowlisted!
        ("LowConf Name", "PERSON", 0.40),           # below threshold -> kept!
    ])
    red = PIIRedactor(secret_key="phase2-test-key", ner_backend=ner, ner_min_score=0.55)
    raw = (
        "Reserve Bank of India circular in Mumbai applies to Ramesh Sharma "
        "living at 42 MG Road, Indiranagar (PAN ABCDE1234F, phone 98765 43210). "
        "See LowConf Name."
    )
    res = red.redact(raw)

    # Structured + high-confidence free-text PII masked
    for secret in ("Ramesh Sharma", "42 MG Road, Indiranagar", "ABCDE1234F", "98765 43210"):
        assert secret not in res.redacted_text
    # Legal/allowlisted terms & below-threshold span preserved
    assert "Reserve Bank of India" in res.redacted_text
    assert "Mumbai" in res.redacted_text
    assert "LowConf Name" in res.redacted_text
    assert res.ner_enabled is True
    assert res.ner_backend == "fake-ner"
    assert res.counts["PAN"] == 1
    assert res.counts["PHONE"] == 1
    assert res.counts["PERSON"] == 1
    assert res.counts["LOCATION"] == 1


def test_ner_failure_falls_back_gracefully_preserving_regex_redaction():
    red = PIIRedactor(secret_key="phase2-test-key", ner_backend=FailingNERBackend())
    res = red.redact("Applicant PAN abcde1234f email test@acme.in")
    assert "abcde1234f" not in res.redacted_text
    assert "test@acme.in" not in res.redacted_text
    assert res.ner_enabled is False
    assert res.counts["PAN"] == 1
    assert res.counts["EMAIL"] == 1


def test_filter_and_sort_spans_handles_overlaps_and_placeholders():
    text = "[REDACTED:PAN:12345678] owned by Vikram Rao"
    spans = [
        NERSpan("PERSON", 0, 23, 0.99),    # overlaps [REDACTED:...] -> dropped
        NERSpan("PERSON", 33, 43, 0.90),   # Vikram Rao
        NERSpan("PERSON", 33, 39, 0.80),   # overlapping shorter span -> dropped
        NERSpan("PERSON", -5, 10, 0.99),   # out of bounds -> dropped
    ]
    kept = filter_and_sort_spans(text, spans, min_score=0.55)
    assert len(kept) == 1
    assert text[kept[0].start : kept[0].end] == "Vikram Rao"


def test_presidio_backend_wrapper_with_mock_analyzer():
    @dataclass
    class _FakeRes:
        entity_type: str
        start: int
        end: int
        score: float

    class _FakeAnalyzer:
        def analyze(self, text, entities, language, score_threshold):
            return [
                _FakeRes("PERSON", 0, 10, 0.88),
                _FakeRes("LOCATION", 14, 19, 0.92),  # "India" -> allowlisted
            ]

    backend = PresidioNERBackend(analyzer=_FakeAnalyzer())
    spans = backend.detect("Anita Roy, in India", min_score=0.55)
    assert len(spans) == 1
    assert spans[0].entity_type == "PERSON"
