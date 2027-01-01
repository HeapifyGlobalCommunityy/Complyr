"""Request validation rules (no database, no network)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.compliance_rules import NBFCLayer, normalize_layer
from orchestration import api as orchestration_api
from team3_remediation.schemas import ImpactAssessmentInput


# ---------- item 6: one NBFC layer vocabulary ----------
@pytest.mark.parametrize("raw, expected", [
    ("middle_layer", NBFCLayer.MIDDLE), ("NBFC-ML", NBFCLayer.MIDDLE), (" nbfc-ml ", NBFCLayer.MIDDLE),
    ("base_layer", NBFCLayer.BASE), ("upper_layer", NBFCLayer.UPPER), ("NBFC-TL", NBFCLayer.TOP),
])
def test_both_layer_spellings_normalise_to_one_value(raw, expected):
    assert normalize_layer(raw) is expected


@pytest.mark.parametrize("raw", ["midle_layer", "UNKNOWN", "", "NBFC-XL"])
def test_unknown_layer_is_rejected(raw):
    with pytest.raises(ValueError):
        normalize_layer(raw)


# ---------- item 7: ImpactAssessmentInput ----------
def _impact(**overrides):
    data = dict(
        impact_id="IMP-1", regulation_source="RBI Digital Lending Directions 2025", clause_id="Clause 4.2",
        clause_text="All borrower data must be localized in India.", citations=["rbi:dld:2025#clause-4.2"],
        nbfc_layer="middle_layer", impacted_product="personal_loan_dla", impacted_journey="onboarding",
        gap_description="LSP stores borrower data outside India.", risk_severity="HIGH",
        compliance_deadline="2026-12-31", verification_confidence=0.95,
    )
    data.update(overrides)
    return ImpactAssessmentInput(**data)


def test_impact_input_stores_canonical_layer():
    assert _impact(nbfc_layer="middle_layer").nbfc_layer is NBFCLayer.MIDDLE


def test_impact_input_rejects_unknown_layer():
    with pytest.raises(ValidationError):
        _impact(nbfc_layer="midle_layer")


def test_impact_input_requires_at_least_one_citation():
    with pytest.raises(ValidationError):
        _impact(citations=[])


def test_impact_input_deadline_must_be_a_date():
    assert _impact(compliance_deadline="2026-12-31").compliance_deadline.isoformat() == "2026-12-31"
    with pytest.raises(ValidationError):
        _impact(compliance_deadline="next month")


# ---------- item 8: orchestration request bodies ----------
AUTH = {"Authorization": "Bearer test-token-123"}
DOCUMENT = {"document_id": "doc-1", "version_id": "v2", "title": "Directions",
            "content_hash": "new", "artifact_ref": "artifact://reg/v2"}


class RecordingService:
    """Stands in for OrchestrationService so these tests check only the HTTP boundary."""
    def __init__(self):
        self.calls = []

    def start_regulatory(self, document, previous_document=None, *, dispatch_targets=None, run_async=False):
        self.calls.append(("regulatory", document))
        return {"status": "ACCEPTED"}

    def start_assessment(self, tenant_id, event, profile, regulation, *, run_async=False):
        self.calls.append(("assessment", event, profile))
        return {"status": "ACCEPTED"}


@pytest.fixture
def client_and_service(monkeypatch):
    fake = RecordingService()
    app = FastAPI()
    app.state.orchestration_service = fake
    app.dependency_overrides[orchestration_api.actor] = lambda: "tenant-a"
    # These tests isolate body validation; operator authorization is covered separately.
    app.dependency_overrides[orchestration_api.regulatory_operator] = lambda: "test-operator"
    app.include_router(orchestration_api.router)
    return TestClient(app), fake


@pytest.mark.parametrize("missing", ["document_id", "version_id", "title", "content_hash", "artifact_ref"])
def test_regulatory_rejects_document_missing_required_field(client_and_service, missing):
    client, fake = client_and_service
    doc = {k: v for k, v in DOCUMENT.items() if k != missing}
    assert client.post("/v1/orchestration/regulatory", json={"document": doc}, headers=AUTH).status_code == 422
    assert fake.calls == []


def test_regulatory_passes_extra_document_fields_through_unchanged(client_and_service):
    client, fake = client_and_service
    doc = {**DOCUMENT, "semantic_changes": [{"citation": "rbi:doc-1#7.2"}], "source_url": "https://rbi.org.in/x"}
    assert client.post("/v1/orchestration/regulatory", json={"document": doc}, headers=AUTH).status_code == 200
    assert fake.calls == [("regulatory", doc)]


@pytest.mark.parametrize("body_patch", [{"event": {}}, {"profile": {"name": "no id"}}])
def test_assessment_rejects_missing_event_id_or_profile_id(client_and_service, body_patch):
    client, fake = client_and_service
    body = {"tenant_id": "tenant-a", "event": {"event_id": "rce-1"}, "profile": {"id": "tenant-a"},
            "regulation": {}, **body_patch}
    assert client.post("/v1/orchestration/assessments", json=body, headers=AUTH).status_code == 422
    assert fake.calls == []
