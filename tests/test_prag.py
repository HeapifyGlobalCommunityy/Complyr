"""Comprehensive security, boundary, and end-to-end tests for Privacy RAG & Dual-Rail Reasoning."""
from __future__ import annotations

import asyncio
from datetime import date

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.prag.dual_rail import (
    DraftAnswer,
    DualRailPipeline,
    LabeledStatement,
    ReleaseStatus,
    SignalLabel,
)
from app.prag.policy import DataZone, Purpose, evaluate_access
from app.prag.redactor import PIIRedactor
from app.prag.retriever import RetrievedPassage, SegregatedRetriever
from app.prag.router import router as prag_router
from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.ports import Clause, Document
from verifier_agent.verifier.schemas import Citation


# ==============================================================================
# In-memory test doubles
# ==============================================================================


class FakeRegSource:
    def __init__(self, passages: list[RetrievedPassage]):
        self._passages = passages

    def search(self, query: str, *, limit: int = 5) -> list[RetrievedPassage]:
        return self._passages[:limit]


class FakeTenantSource:
    def __init__(self, passages: list[RetrievedPassage]):
        self._passages = passages
        self.calls: list[tuple[str, DataZone, str]] = []

    def search(self, tenant_id: str, zone: DataZone, query: str, *, limit: int = 5) -> list[RetrievedPassage]:
        self.calls.append((tenant_id, zone, query))
        return [p for p in self._passages if p.zone == zone][:limit]


class FakeCorpus:
    docs = {"MD-DLD-2025": Document("MD-DLD-2025", "active", date(2025, 6, 1))}
    clauses = {
        ("MD-DLD-2025", "4.2"): Clause(
            "4.2",
            "MD-DLD-2025",
            "The NBFC shall ensure all borrower data collected by LSPs is stored only in servers located in India.",
            page=7,
            applicability={"layers": ["Middle", "Upper"]},
        )
    }

    async def get_document(self, d):
        return self.docs.get(d)

    async def get_clause(self, d, c):
        return self.clauses.get((d, c))


class FakeGraph:
    async def entity_exists(self, t, et, eid):
        return (t, eid) == ("acme", "lsp-1")


class FakeVerifierLLM:
    model_name = "fake-verifier"

    async def complete_json(self, system, user):
        if "split a compliance answer" in system:
            return {
                "claims": [
                    {
                        "text": "The NBFC shall ensure all borrower data collected by LSPs is stored only in servers located in India.",
                        "kind": "regulatory",
                        "document_id": "MD-DLD-2025",
                        "clause_id": "4.2",
                    }
                ]
            }
        return {"status": "supported", "reason": "verbatim match"}


class HallucinatingBackend:
    model_name = "hallucinating-test-llm"

    async def synthesize(self, query, purpose, reg_passages, tenant_passages):
        return DraftAnswer(
            summary="This product is RBI approved and guarantees zero hallucinations!",
            statements=[
                LabeledStatement(label=SignalLabel.REGULATORY_REQUIREMENT, text="RBI approved")
            ],
            citations=[Citation(document_id="MD-DLD-2025", clause_id="4.2", quote="not in source at all")],
            model_name=self.model_name,
        )


def _sample_reg_passage():
    return RetrievedPassage(
        passage_id="reg:1:1",
        zone=DataZone.REGULATORY_CORPUS,
        document_id="MD-DLD-2025",
        clause_id="4.2",
        text="The NBFC shall ensure all borrower data collected by LSPs is stored only in servers located in India.",
        page=7,
    )


def _sample_tenant_passage(tenant_id="acme"):
    return RetrievedPassage(
        passage_id="pol:1:1",
        zone=DataZone.INTERNAL_POLICY,
        document_id="POL-DLD-1",
        clause_id="7.2",
        text=(
            "Owner Rajesh (rajesh@acme.in, +91 9876543210), PAN ABCDE1234F, "
            "Aadhaar 2345 6789 0123, IFSC HDFC0001234, account 123456789012, "
            "UPI rajesh@okaxis reviews LSP security quarterly."
        ),
        metadata={"tenant_id": tenant_id},
    )


# ==============================================================================
# 1. PII Redactor Tests
# ==============================================================================


def test_redactor_masks_all_indian_pii_categories_deterministically():
    red = PIIRedactor(secret_key="test-secret")
    raw = (
        "Borrower email alice@example.com phone +91 9876543210 PAN ABCDE1234F "
        "Aadhaar 2345 6789 0124 IFSC HDFC0001234 account 123456789012 UPI alice@okhdfcbank"
    )
    res1 = red.redact(raw)
    res2 = red.redact(raw)

    assert res1.redacted_text == res2.redacted_text  # deterministic HMAC tokens
    assert res1.had_pii is True
    for leaked in ["alice@example.com", "9876543210", "ABCDE1234F", "2345 6789 0124", "HDFC0001234", "123456789012", "alice@okhdfcbank"]:
        assert leaked not in res1.redacted_text
    assert res1.counts.get("EMAIL") == 1
    assert res1.counts.get("PAN") == 1
    assert res1.counts.get("AADHAAR") == 1
    assert res1.counts.get("IFSC") == 1
    assert res1.counts.get("PHONE") == 1
    assert res1.counts.get("BANK_ACCOUNT") == 1
    assert res1.counts.get("UPI") == 1


def test_redactor_empty_and_clean_text_boundaries():
    red = PIIRedactor(secret_key="test-secret")
    assert red.redact("").redacted_text == ""
    assert red.redact("").had_pii is False
    clean = "RBI Master Direction on KYC applies to Middle Layer NBFCs."
    assert red.redact(clean).redacted_text == clean
    assert red.redact(clean).total_redacted == 0


def test_redactor_regression_lowercase_and_formatted_phone():
    red = PIIRedactor(secret_key="test-secret")
    sample = "pan abcde1234f ifsc hdfc0001234 call 98765 43210 or 98765-43210"
    out = red.redact(sample)
    for raw in ("abcde1234f", "hdfc0001234", "98765 43210", "98765-43210"):
        assert raw not in out.redacted_text
    assert out.counts.get("PAN") == 1
    assert out.counts.get("IFSC") == 1
    assert out.counts.get("PHONE") == 2


def test_prag_write_cannot_escalate_to_sensitive_evidence():
    dec = evaluate_access(
        tenant_id="acme",
        caller_scopes={"prag:write"},
        purpose=Purpose.AUDIT_EXPORT,
        requested_zones=[DataZone.SENSITIVE_EVIDENCE, DataZone.REGULATORY_CORPUS],
    )
    assert dec.is_allowed is False
    assert "SENSITIVE_EVIDENCE" in dec.denied_zones
    assert "REGULATORY_CORPUS" in dec.denied_zones


# ==============================================================================
# 2. PBAC Policy Tests
# ==============================================================================


def test_pbac_denies_customer_data_and_missing_scopes():
    # CUSTOMER_DATA is always denied
    d = evaluate_access(
        tenant_id="acme",
        caller_scopes={"documents:read", "prag:read", "prag:write", "remediation:read"},
        purpose=Purpose.AUDIT_EXPORT,
        requested_zones=[DataZone.CUSTOMER_DATA],
    )
    assert d.is_allowed is False
    assert "CUSTOMER_DATA" in d.denied_zones

    # REGULATORY_QA cannot access INTERNAL_POLICY even with prag:read
    d2 = evaluate_access(
        tenant_id="acme",
        caller_scopes={"documents:read", "prag:read"},
        purpose=Purpose.REGULATORY_QA,
        requested_zones=[DataZone.REGULATORY_CORPUS, DataZone.INTERNAL_POLICY],
    )
    assert d2.allowed_zones == (DataZone.REGULATORY_CORPUS,)
    assert "INTERNAL_POLICY" in d2.denied_zones

    # Empty tenant_id fails closed
    with pytest.raises(ValueError, match="tenant_id"):
        evaluate_access(
            tenant_id="   ",
            caller_scopes={"documents:read"},
            purpose=Purpose.REGULATORY_QA,
            requested_zones=[DataZone.REGULATORY_CORPUS],
        )


# ==============================================================================
# 3. Segregated Retriever Tenant Isolation & Redaction Tests
# ==============================================================================


def test_retriever_segregates_and_blocks_cross_tenant_leak():
    tenant_src = FakeTenantSource([
        _sample_tenant_passage(tenant_id="acme"),
        _sample_tenant_passage(tenant_id="other-nbfc"),
    ])
    retriever = SegregatedRetriever(
        regulatory_source=FakeRegSource([_sample_reg_passage()]),
        tenant_source=tenant_src,
    )
    decision = evaluate_access(
        tenant_id="acme",
        caller_scopes={"documents:read", "prag:read"},
        purpose=Purpose.COMPLIANCE_CHECK,
        requested_zones=[DataZone.REGULATORY_CORPUS, DataZone.INTERNAL_POLICY],
    )
    reg, ten, counts = retriever.retrieve(decision, "LSP data storage")
    assert len(reg) == 1
    assert len(ten) == 1  # other-nbfc passage dropped by defense-in-depth check
    assert ten[0].redacted is True
    assert "ABCDE1234F" not in ten[0].text
    assert counts["PAN"] == 1


# ==============================================================================
# 4. Dual-Rail Reasoning & Verifier Gate Tests
# ==============================================================================


def test_dual_rail_releases_verified_and_separates_signals():
    retriever = SegregatedRetriever(
        regulatory_source=FakeRegSource([_sample_reg_passage()]),
        tenant_source=FakeTenantSource([_sample_tenant_passage("acme")]),
    )
    verifier = VerifierAgent(FakeCorpus(), FakeGraph(), FakeVerifierLLM())
    pipeline = DualRailPipeline(retriever=retriever, verifier=verifier)

    result = asyncio.run(
        pipeline.run(
            tenant_id="acme",
            caller_scopes={"documents:read", "prag:read"},
            purpose=Purpose.COMPLIANCE_CHECK,
            query="Check LSP data localization for PAN ABCDE1234F",
            requested_zones=[DataZone.REGULATORY_CORPUS, DataZone.INTERNAL_POLICY, DataZone.CUSTOMER_DATA],
            tenant_profile={"layer": "Middle"},
        )
    )
    assert result.status == ReleaseStatus.RELEASED
    assert result.released is True
    assert "CUSTOMER_DATA" in result.denied_zones
    assert result.redaction_counts.get("PAN", 0) >= 2  # query + policy passage
    assert "ABCDE1234F" not in result.summary
    labels = {s["label"] for s in result.statements}
    assert {"REGULATORY_REQUIREMENT", "TENANT_FACT", "AI_RECOMMENDATION"} <= labels
    assert len(result.audit_sha256) == 64


def test_dual_rail_blocks_hallucinated_or_forbidden_output():
    retriever = SegregatedRetriever(
        regulatory_source=FakeRegSource([_sample_reg_passage()]),
        tenant_source=FakeTenantSource([_sample_tenant_passage("acme")]),
    )
    verifier = VerifierAgent(FakeCorpus(), FakeGraph(), FakeVerifierLLM())
    pipeline = DualRailPipeline(retriever=retriever, verifier=verifier, backend=HallucinatingBackend())

    result = asyncio.run(
        pipeline.run(
            tenant_id="acme",
            caller_scopes={"documents:read", "prag:read"},
            purpose=Purpose.COMPLIANCE_CHECK,
            query="Check LSP compliance",
            requested_zones=[DataZone.REGULATORY_CORPUS],
        )
    )
    assert result.status == ReleaseStatus.BLOCKED
    assert result.released is False
    assert result.statements == []
    assert any("FORBIDDEN" in c or "QUOTE" in c for c in result.failed_checks)


def test_dual_rail_denies_when_no_zone_allowed():
    retriever = SegregatedRetriever(regulatory_source=FakeRegSource([_sample_reg_passage()]))
    verifier = VerifierAgent(FakeCorpus(), FakeGraph(), FakeVerifierLLM())
    pipeline = DualRailPipeline(retriever=retriever, verifier=verifier)

    result = asyncio.run(
        pipeline.run(
            tenant_id="acme",
            caller_scopes=set(),  # no scopes
            purpose=Purpose.COMPLIANCE_CHECK,
            query="Anything",
            requested_zones=[DataZone.CUSTOMER_DATA, DataZone.INTERNAL_POLICY],
        )
    )
    assert result.status == ReleaseStatus.DENIED
    assert result.released is False


# ==============================================================================
# 5. FastAPI Router Tests
# ==============================================================================


def test_prag_router_endpoints():
    retriever = SegregatedRetriever(
        regulatory_source=FakeRegSource([_sample_reg_passage()]),
        tenant_source=FakeTenantSource([_sample_tenant_passage("acme")]),
    )
    verifier = VerifierAgent(FakeCorpus(), FakeGraph(), FakeVerifierLLM())
    app = FastAPI()
    app.state.prag_pipeline = DualRailPipeline(retriever=retriever, verifier=verifier)

    @app.middleware("http")
    async def inject_auth(request: Request, call_next):
        tid = request.headers.get("X-Test-Tenant")
        if tid:
            request.state.tenant_id = tid
            scopes = request.headers.get("X-Test-Scopes", "")
            request.state.api_key_scopes = {s.strip() for s in scopes.split(",") if s.strip()}
        return await call_next(request)

    app.include_router(prag_router)
    client = TestClient(app)

    # Unauthenticated -> 401
    assert client.post("/v1/prag/redact", json={"text": "hello"}).status_code == 401

    headers = {"X-Test-Tenant": "acme", "X-Test-Scopes": "documents:read,prag:read"}
    r = client.post("/v1/prag/redact", headers=headers, json={"text": "PAN ABCDE1234F"})
    assert r.status_code == 200
    assert "ABCDE1234F" not in r.json()["redacted_text"]

    # Retrieve CUSTOMER_DATA only -> 403
    denied = client.post(
        "/v1/prag/retrieve",
        headers=headers,
        json={"query": "borrower", "purpose": "AUDIT_EXPORT", "zones": ["CUSTOMER_DATA"]},
    )
    assert denied.status_code == 403

    # Dual-rail reasoning -> 200; conservatively NEEDS_HUMAN when no LLM API key is set (skip_claims=True)
    ok = client.post(
        "/v1/prag/reason",
        headers=headers,
        json={"query": "LSP data localization", "purpose": "COMPLIANCE_CHECK"},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] in {"RELEASED", "NEEDS_HUMAN"}
    assert len(ok.json()["audit_sha256"]) == 64
