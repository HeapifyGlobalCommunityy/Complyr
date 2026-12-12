from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from compliance.models import ComplianceCheckRequest
from regulatory.models import (
    AuditEvent,
    IngestionJob,
    IngestionStatus,
    Obligation,
    Regulation,
    RegulationClause,
    RegulationType,
    SourceSpan,
)
from regulatory.repositories import InMemoryAuditRepo, InMemoryJobRepo, InMemoryRegulationRepo
from regulatory.source_spans import exact_span, obligation_spans


def regulation(regulation_id="reg-1"):
    return Regulation(
        id=regulation_id,
        title="Sample circular",
        document_type=RegulationType.circular,
        source="local fixture",
        content_hash="a" * 64,
        version=1,
    )


def test_models_enforce_source_span_and_request_contract():
    with pytest.raises(ValidationError):
        SourceSpan(page=0, char_start=5, char_end=3)
    request = ComplianceCheckRequest(
        product="loan", journey="onboarding", customer_type="retail", nbfc_layer="middle"
    )
    assert request.data_elements == []
    with pytest.raises(ValidationError):
        ComplianceCheckRequest(
            product="loan", journey="onboarding", customer_type="retail", nbfc_layer="middle",
            tenant_id="client supplied",
        )


def test_regulation_and_obligation_are_tenant_scoped():
    repo = InMemoryRegulationRepo()
    item = regulation()
    repo.save_regulation("tenant-a", item)
    clause = RegulationClause(
        id="clause-1", regulation_id=item.id, text="Entities shall retain records.",
        source_span=SourceSpan(page=1, char_start=0, char_end=30),
    )
    obligation = Obligation(
        id="obl-1", regulation_id=item.id, clause_id=clause.id,
        text=clause.text, source_span=clause.source_span,
    )
    clause.obligations.append(obligation)
    repo.save_clause("tenant-a", clause)
    repo.save_obligation("tenant-a", obligation)

    assert repo.get_regulation("tenant-a", item.id) is not None
    assert repo.get_regulation("tenant-b", item.id) is None
    assert repo.list_clauses("tenant-b", item.id) is None
    assert repo.list_obligations("tenant-b", item.id) == []


def test_job_idempotency_is_scoped_by_tenant():
    repo = InMemoryJobRepo()
    job = IngestionJob(job_id="job-1", tenant_id="tenant-a", idempotency_key="same-key")
    repo.save_job(job)
    assert repo.get_by_idempotency_key("tenant-a", "same-key").job_id == "job-1"
    assert repo.get_by_idempotency_key("tenant-b", "same-key") is None
    assert repo.get_job("tenant-b", "job-1") is None


def test_audit_events_are_tenant_scoped_and_jobs_have_aware_timestamps():
    repo = InMemoryAuditRepo()
    job = IngestionJob(job_id="job-1", tenant_id="tenant-a", status=IngestionStatus.queued)
    assert job.created_at.tzinfo is not None
    repo.append(AuditEvent(
        event_id="evt-1", tenant_id="tenant-a", event_type="ingestion.triggered",
        created_at=datetime.now(timezone.utc),
    ))
    assert len(repo.list_events("tenant-a")) == 1
    assert repo.list_events("tenant-b") == []


def test_adapter_only_returns_exact_offsets_and_marks_candidates_for_review():
    source = "Heading. Entities shall retain the customer record."
    clause = "Entities shall retain the customer record."
    start = source.index(clause)
    assert exact_span(source, clause, start, start + len(clause)) == (
        start, start + len(clause)
    )
    assert exact_span(source, "invented source", 0, 10) is None
    candidates = list(obligation_spans(source, clause, (start, len(source))))
    assert candidates == [(start, start + len(clause), clause)]
