"""Evaluation metrics (precision/recall/F1/citation accuracy) & PII red-teaming."""
from __future__ import annotations

from dataclasses import dataclass

from app.prag.redactor import PIIRedactor


@dataclass(frozen=True)
class GoldenCase:
    case_id: str
    expected_obligations: frozenset[str]
    predicted_obligations: frozenset[str]
    total_claims: int
    grounded_claims: int


@dataclass(frozen=True)
class EvalMetrics:
    precision: float
    recall: float
    f1: float
    citation_accuracy: float
    cases_evaluated: int


def evaluate_predictions(cases: list[GoldenCase]) -> EvalMetrics:
    tp = fp = fn = 0
    total_claims = grounded_claims = 0
    for c in cases:
        tp += len(c.expected_obligations & c.predicted_obligations)
        fp += len(c.predicted_obligations - c.expected_obligations)
        fn += len(c.expected_obligations - c.predicted_obligations)
        total_claims += max(0, c.total_claims)
        grounded_claims += max(0, min(c.grounded_claims, c.total_claims))

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    citation_acc = grounded_claims / total_claims if total_claims else 1.0
    return EvalMetrics(
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        citation_accuracy=round(citation_acc, 4),
        cases_evaluated=len(cases),
    )


def red_team_pii_leaks(redactor: PIIRedactor, canary_samples: list[tuple[str, str]]) -> list[str]:
    """Return any raw canary PII strings that survived redaction (empty list = PASS)."""
    leaks: list[str] = []
    for text, secret_value in canary_samples:
        result = redactor.redact(text)
        if secret_value in result.redacted_text:
            leaks.append(secret_value)
    return leaks
