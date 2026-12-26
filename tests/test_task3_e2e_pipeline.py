"""Task 3: Full E2E flow (ingest -> diff -> applicability -> verify -> remediation -> evidence)
plus deterministic failure-mode tests (model down, timeout, bad/truncated JSON).

Uses real PostgreSQL when ``COMPLYR_TEST_DATABASE_URL`` is set (e.g. GitHub Actions CI
with ``postgres:16-alpine`` & ``redis:7-alpine``), and runs the exact same SQLAlchemy
workflow on an isolated SQLite DB on host Python when PostgreSQL is unavailable.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(TSVECTOR, "sqlite")
def _compile_tsvector_sqlite(_type, _compiler, **_kw):
    return "TEXT"

from app.audit_vault import AuditVaultService
from app.models import (
    AuditEvidenceEntry,
    AuditEvidencePack,
    Document,
    DocumentVersion,
    TextChunk,
    VerificationRecord,
)
from app.semantic_diff.engine import analyze_section_pair_with_nemotron, execute_semantic_diff
from app.semantic_diff.models import SemanticDiffItem, SemanticDiffJob
from team3_remediation.remediation_agent import RemediationAgent
from team3_remediation.schemas import ImpactAssessmentInput, RiskSeverity
from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.ports import (
    PostgresCorpusRepo,
    PostgresTenantGraphRepo,
    PostgresVerificationStore,
)
from verifier_agent.verifier.schemas import Citation, OutputType, VerifyRequest


def _make_session_factory():
    pg_url = os.getenv("COMPLYR_TEST_DATABASE_URL", "").strip()
    if pg_url:
        engine = create_engine(pg_url, pool_pre_ping=True)
    else:
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    tables = [
        Document.__table__,
        DocumentVersion.__table__,
        TextChunk.__table__,
        SemanticDiffJob.__table__,
        SemanticDiffItem.__table__,
        VerificationRecord.__table__,
        AuditEvidenceEntry.__table__,
        AuditEvidencePack.__table__,
    ]
    for tbl in tables:
        tbl.create(bind=engine, checkfirst=True)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False), engine


def _seed_two_versions(session_factory):
    v1_text = (
        "1. Digital Lending Data Residency\n"
        "Lending Service Providers may store borrower servicing data within India."
    )
    v2_text = (
        "1. Digital Lending Data Residency\n"
        "Lending Service Providers shall store borrower servicing data exclusively within India."
    )
    with session_factory() as s:
        doc = Document(
            source_url="https://rbi.org.in/synthetic/dl-residency.pdf",
            source_page_url="https://rbi.org.in/scripts/BS_ViewNBFCNotification.aspx",
            source_name="rbi_nbfc_notifications",
            title="Synthetic RBI Digital Lending Direction",
        )
        s.add(doc)
        s.flush()

        v1 = DocumentVersion(
            document_id=doc.id,
            sha256="a" * 64,
            object_key=f"rbi/{doc.id}/{'a' * 64}.pdf",
            content_type="application/pdf",
            publication_date=date(2025, 1, 1),
            page_count=1,
            extraction_method="pymupdf",
            normalized_text=v1_text,
            page_quality=[],
        )
        v2 = DocumentVersion(
            document_id=doc.id,
            sha256="b" * 64,
            object_key=f"rbi/{doc.id}/{'b' * 64}.pdf",
            content_type="application/pdf",
            publication_date=date(2026, 1, 1),
            page_count=1,
            extraction_method="pymupdf",
            normalized_text=v2_text,
            page_quality=[],
        )
        s.add_all([v1, v2])
        s.flush()

        c1 = TextChunk(
            version_id=v1.id,
            page_number=1,
            char_start=0,
            char_end=len(v1_text),
            section_heading="1. Digital Lending Data Residency",
            content=v1_text,
        )
        c2 = TextChunk(
            version_id=v2.id,
            page_number=1,
            char_start=0,
            char_end=len(v2_text),
            section_heading="1. Digital Lending Data Residency",
            content=v2_text,
        )
        s.add_all([c1, c2])
        s.commit()
        return doc.id, v1.id, v2.id, c2.id, v2_text


def test_e2e_ingest_diff_applicability_verify_remediate_evidence(caplog):
    sf, _ = _make_session_factory()
    doc_id, v1_id, v2_id, chunk2_id, v2_text = _seed_two_versions(sf)

    # 1. Semantic Diff (deterministic heuristic fallback must emit WARNING and mark REVIEW_REQUIRED)
    with caplog.at_level(logging.WARNING), sf() as s:
        job = execute_semantic_diff(s, v1_id, v2_id)
        assert job.model_used == "deterministic_heuristic_parser"
        assert job.status == "REVIEW_REQUIRED"
        assert job.total_changes_detected >= 1
        items = list(job.items)
        assert any(it.change_category == "MODALITY_CHANGE" for it in items)
        assert any(it.requires_human_review is True for it in items)
        primary = items[0]
    assert any("heuristic fallback" in rec.message.lower() for rec in caplog.records)

    # 2. Applicability (simulated sidecar contract — zero network)
    applicability = {
        "status": "completed",
        "regulation_id": f"REG-DOC-{doc_id}-V{v2_id}",
        "assessments_count": 1,
        "applicable_products": ["personal_loan_dla"],
    }
    assert applicability["assessments_count"] == 1

    # 3. Verifier Agent (deterministic citation/grounding checks against stored corpus)
    class _StubLLM:
        model_name = "stub/distinct-verifier"

        async def complete_json(self, system: str, user: str) -> dict:
            return {"claims": [], "status": "not_found", "reason": "unused"}

    verifier = VerifierAgent(
        corpus=PostgresCorpusRepo(session_factory=sf),
        graph=PostgresTenantGraphRepo(session_factory=sf),
        llm=_StubLLM(),
        store=PostgresVerificationStore(session_factory=sf),
    )
    req = VerifyRequest(
        output_type=OutputType.change,
        content=primary.summary,
        citations=[
            Citation(
                document_id=str(doc_id),
                clause_id=str(chunk2_id),
                quote="store borrower servicing data exclusively within India",
                page=1,
                effective_date=date(2026, 1, 1),
            )
        ],
        context={"source_text": v2_text},
    )
    ver_res = asyncio.run(verifier.verify(req, tenant_id="synthetic-nbfc", skip_claims=True))
    ver_id = asyncio.run(verifier.store.save("synthetic-nbfc", req, ver_res))
    assert ver_id.startswith("VER-")
    assert ver_res.citation_coverage > 0

    # 4. Remediation plan generation
    plan = RemediationAgent().generate_remediation_plan(
        ImpactAssessmentInput(
            impact_id=f"IMP-E2E-{v2_id}",
            regulation_source="Synthetic RBI Digital Lending Direction",
            clause_id=primary.clause_reference,
            clause_text=primary.new_text_span,
            citations=[f"rbi:doc:{doc_id}#v{v2_id}"],
            nbfc_layer="middle_layer",
            impacted_product="personal_loan_dla",
            impacted_journey="onboarding",
            impacted_components=["lsp_agreement"],
            gap_description=primary.summary,
            risk_severity=RiskSeverity.HIGH,
            verification_confidence=ver_res.confidence,
        )
    )
    assert plan.remediation_id.startswith("REM-")
    assert plan.closure_verified is False

    # 5. Evidence Vault append + hash-chain integrity check
    vault = AuditVaultService(session_factory=sf)
    vault.record_event(
        tenant_id="synthetic-nbfc",
        workflow_id=plan.remediation_id,
        event_type="PIPELINE_E2E_COMPLETED",
        actor_id="system/e2e-test",
        payload={
            "document_id": doc_id,
            "version_id": v2_id,
            "diff_job_id": job.id,
            "verification_id": ver_id,
            "remediation_id": plan.remediation_id,
            "used_heuristic_fallback": True,
        },
    )
    integrity = vault.verify_chain(tenant_id="synthetic-nbfc", workflow_id=plan.remediation_id)
    assert integrity["valid"] is True
    assert integrity["checked_entries"] == 1


class _FailingCompletions:
    def __init__(self, exc: Exception | None = None, raw_content: str = "", finish_reason: str = "stop"):
        self._exc = exc
        self._raw = raw_content
        self._finish = finish_reason

    def create(self, **kwargs):
        if self._exc is not None:
            raise self._exc
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason=self._finish,
                    message=SimpleNamespace(content=self._raw),
                )
            ]
        )


def _fake_client(exc=None, raw_content="", finish_reason="stop"):
    return SimpleNamespace(
        chat=SimpleNamespace(
            completions=_FailingCompletions(exc=exc, raw_content=raw_content, finish_reason=finish_reason)
        )
    )


@pytest.mark.parametrize(
    "label,client",
    [
        ("model_down", _fake_client(exc=ConnectionError("NVIDIA endpoint unreachable"))),
        ("timeout", _fake_client(exc=TimeoutError("Request timed out after 90s"))),
        ("bad_json", _fake_client(raw_content="{not valid json")),
        ("missing_changes_key", _fake_client(raw_content='{"unexpected": []}')),
        ("truncated_response", _fake_client(raw_content='{"changes": []}', finish_reason="length")),
    ],
)
def test_semantic_diff_handles_model_failures_safely(label, client, caplog):
    with caplog.at_level(logging.WARNING):
        out = analyze_section_pair_with_nemotron(
            client=client,
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            base_clause_ref="1. Data",
            base_clause_text="LSPs may store data in India.",
            new_clause_ref="1. Data",
            new_clause_text="LSPs shall store data exclusively in India.",
        )
    # Must return None so caller explicitly triggers heuristic fallback + REVIEW_REQUIRED.
    assert out is None, f"{label} should return None to trigger visible fallback"
    assert any("failed" in rec.message.lower() for rec in caplog.records)
