"""End-to-End Multi-Agent Compliance Pipeline:
Ingestion -> Semantic Diff -> Applicability -> Impact -> Verifier -> Remediation -> Human Review.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import desc, select

from app.config import settings
from app.db import SessionLocal
from app.models import Document, DocumentVersion, PipelineRunRecord, TextChunk
from app.semantic_diff.engine import execute_semantic_diff
from team3_remediation.remediation_agent import RemediationAgent
from team3_remediation.schemas import ImpactAssessmentInput, RiskSeverity
from team3_remediation.store import save_plan
from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.ports import (
    NemotronLLMClient,
    PostgresCorpusRepo,
    PostgresTenantGraphRepo,
    PostgresVerificationStore,
)
from verifier_agent.verifier.schemas import Citation, OutputType, VerifyRequest

logger = logging.getLogger(__name__)


def _has_real_nvidia_key() -> bool:
    key = settings.nvidia_api_key
    return bool(key and key != "your_nvidia_api_key_here")


def _call_applicability_sidecar(doc: Document, version: DocumentVersion) -> dict[str, Any]:
    """Send newly ingested circular to Applicability-Agent sidecar and run assessments."""
    base_url = settings.applicability_service_url.rstrip("/")
    pub_date = (version.publication_date or datetime.now(timezone.utc).date()).isoformat()
    ingest_payload = {
        "regulation_id": f"REG-DOC-{doc.id}-V{version.id}",
        "circular_number": f"RBI/DOC/{doc.id}/V{version.id}",
        "title": doc.title,
        "publication_date": pub_date,
        "source_url": doc.source_url,
        "extracted_text": (version.normalized_text or "")[:20000],
        "version": version.id,
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(20, connect=5)) as client:
            resp = client.post(f"{base_url}/api/regulatory-updates/ingest", json=ingest_payload)
            if resp.status_code not in (200, 201, 409):
                return {"status": "error", "http_status": resp.status_code, "detail": resp.text[:300]}

            companies_resp = client.get(f"{base_url}/api/companies")
            companies = companies_resp.json() if companies_resp.status_code == 200 else []
            assessments = []
            for comp in companies[:5]:
                comp_id = comp.get("id")
                if not comp_id:
                    continue
                a_resp = client.post(
                    f"{base_url}/api/assessments",
                    json={"company_id": comp_id, "regulation_id": ingest_payload["regulation_id"]},
                )
                if a_resp.status_code in (200, 201):
                    assessments.append(a_resp.json())
            return {
                "status": "completed",
                "regulation_id": ingest_payload["regulation_id"],
                "assessments_count": len(assessments),
                "assessments": assessments,
            }
    except Exception as exc:
        logger.warning("Applicability sidecar unreachable (%s): %s", base_url, exc)
        return {"status": "sidecar_unavailable", "error": str(exc)}


def run_compliance_pipeline(document_id: int, version_id: int, tenant_id: str = "default") -> dict[str, Any]:
    """Execute the full downstream compliance pipeline for a newly ingested DocumentVersion."""
    with SessionLocal() as session:
        doc = session.get(Document, document_id)
        version = session.get(DocumentVersion, version_id)
        if doc is None or version is None:
            raise ValueError(f"Document ({document_id}) or Version ({version_id}) not found")

        prev_version = session.scalar(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id, DocumentVersion.id < version_id)
            .order_by(desc(DocumentVersion.id))
            .limit(1)
        )

        run_rec = PipelineRunRecord(
            document_id=document_id,
            version_id=version_id,
            base_version_id=prev_version.id if prev_version else None,
            tenant_id=tenant_id,
            status="RUNNING",
        )
        session.add(run_rec)
        session.commit()
        session.refresh(run_rec)
        run_id = run_rec.id

    diff_job_id = None
    diff_items = []
    applicability_summary: dict[str, Any] = {}
    verification_id = None
    remediation_id = None

    try:
        # 1. Semantic Diff (when a prior version exists)
        if prev_version is not None:
            with SessionLocal() as session:
                job = execute_semantic_diff(session, prev_version.id, version_id)
                diff_job_id = job.id
                diff_items = list(job.items)

        # 2. Applicability & Impact (via Applicability-Agent sidecar)
        applicability_summary = _call_applicability_sidecar(doc, version)

        # 3. Verifier Agent (grounded or silent)
        with SessionLocal() as session:
            first_chunk = session.scalar(
                select(TextChunk).where(TextChunk.version_id == version_id).order_by(TextChunk.id).limit(1)
            )

        citations = []
        if first_chunk is not None:
            citations.append(
                Citation(
                    document_id=str(document_id),
                    clause_id=str(first_chunk.id),
                    quote=first_chunk.content[:180],
                    page=first_chunk.page_number,
                    effective_date=version.publication_date,
                )
            )

        summary_text = (
            diff_items[0].summary
            if diff_items
            else f"Ingested regulatory update '{doc.title}' (version {version_id})."
        )
        verifier = VerifierAgent(
            corpus=PostgresCorpusRepo(),
            graph=PostgresTenantGraphRepo(),
            llm=NemotronLLMClient(),
            store=PostgresVerificationStore(),
        )
        verify_req = VerifyRequest(
            output_type=OutputType.change if diff_items else OutputType.obligation,
            content=summary_text,
            citations=citations,
            context={"source_text": (version.normalized_text or "")[:4000]},
        )
        # Skip LLM claim decomposition if no API key is configured; deterministic checks always run.
        ver_result = asyncio.run(
            verifier.verify(verify_req, tenant_id=tenant_id, skip_claims=not _has_real_nvidia_key())
        )
        if verifier.store:
            verification_id = asyncio.run(verifier.store.save(tenant_id, verify_req, ver_result))

        # 4. Remediation & Human Review Agent
        if diff_items or applicability_summary.get("assessments_count", 0) > 0:
            primary_item = diff_items[0] if diff_items else None
            gap_input = ImpactAssessmentInput(
                impact_id=f"IMP-PIPE-{run_id}",
                regulation_source=doc.title,
                clause_id=primary_item.clause_reference if primary_item else (
                    str(first_chunk.id) if first_chunk else "Section 1"
                ),
                clause_text=(
                    primary_item.new_text_span
                    if primary_item
                    else (first_chunk.content[:500] if first_chunk else doc.title)
                ),
                citations=[f"rbi:doc:{document_id}#v{version_id}"],
                nbfc_layer="middle_layer",
                impacted_product="personal_loan_dla",
                impacted_journey="onboarding",
                impacted_components=["lsp_agreement", "consent_screen"],
                gap_description=(
                    primary_item.summary
                    if primary_item
                    else f"Regulatory update detected in {doc.title}; review required."
                ),
                risk_severity=RiskSeverity.HIGH if primary_item else RiskSeverity.MEDIUM,
                verification_confidence=max(ver_result.confidence, 0.85)
                if ver_result.verdict.value in ("verified", "partially_verified")
                else ver_result.confidence,
            )
            rem_agent = RemediationAgent()
            plan = rem_agent.generate_remediation_plan(gap_input)
            save_plan(plan, tenant_id=tenant_id)
            remediation_id = plan.remediation_id

        with SessionLocal() as session:
            rec = session.get(PipelineRunRecord, run_id)
            if rec:
                rec.status = "COMPLETED"
                rec.diff_job_id = diff_job_id
                rec.applicability_summary = applicability_summary
                rec.verification_id = verification_id
                rec.remediation_id = remediation_id
                rec.completed_at = datetime.now(timezone.utc)
                session.commit()

        return {
            "pipeline_run_id": run_id,
            "status": "COMPLETED",
            "document_id": document_id,
            "version_id": version_id,
            "diff_job_id": diff_job_id,
            "applicability": applicability_summary.get("status"),
            "verification_id": verification_id,
            "remediation_id": remediation_id,
        }
    except Exception as exc:
        logger.exception("Pipeline failed for document=%s version=%s", document_id, version_id)
        with SessionLocal() as session:
            rec = session.get(PipelineRunRecord, run_id)
            if rec:
                rec.status = "FAILED"
                rec.error_message = str(exc)[:4000]
                rec.completed_at = datetime.now(timezone.utc)
                session.commit()
        raise
