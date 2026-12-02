# Complyr — The Compliance Operating System for Indian NBFCs

Complyr is an AI-native, API-first **Regulatory Change to Control** platform for Indian Non-Banking Financial Companies (NBFCs). It continuously ingests Reserve Bank of India (RBI) circulars, Master Directions, and notifications, detects semantic changes in regulatory obligations, determines NBFC-specific applicability and operational impact, verifies every claim against cited source spans ("grounded or silent"), and produces executable, human-approved remediation plans and immutable audit evidence.

All five cohort agent modules (#1–#5) and **Core Integration & Wiring (Section A)** are now unified on `main`. This README documents **what is built and wired today** versus **what remains** against the *Complyr v1.0 Product Specification (November 2026)*.

---

## Status Summary

| Workstream / Component | Spec Reference | Current State | Integration Status |
|---|---|---|---|
| **1. Ingestion Agent** (`app/`) | §5.1.1, Workstream 1 | **Done** | Wired in `app/main.py`, Celery & Alembic Postgres |
| **2. Semantic Diff Agent** (`app/semantic_diff/`) | §5.1.2, Workstream 2 | **Done** | Wired in `app/main.py` (`/diff/*`) & Alembic Postgres |
| **3. Applicability & Impact Agents** (`Applicability-Agent/`) | §5.1.3–4, Workstream 2 | **Done** | Wired as Docker sidecar (`applicability:8001`) called by `app/pipeline.py` |
| **4. Verifier Agent** (`verifier_agent/`) | §5.1.5, Workstream 3 | **Done** | Mounted in `app/main.py` (`/v1/verify*`) with Postgres `CorpusRepo`, `TenantGraphRepo`, `VerificationStore` & `NemotronLLMClient` |
| **5. Remediation & Human Review** (`team3_remediation/`) | §5.1.6 & §5.1.8 | **Done** | Mounted in `app/main.py` (`/v1/compliance/remediate*`) with PostgreSQL persistence (`remediation_plans`, `remediation_decisions`) |
| **6. End-to-End Celery Pipeline & Orchestration** (`app/pipeline.py`, `orchestration/`) | §5.1 | **Done** | Automated `Ingestion → Semantic Diff → Applicability → Verifier → Remediation` task triggered on new versions + `/pipeline/*` & orchestration routes |
| **7. Audit Agent & Evidence Vault** | §5.1.7, Workstream 5 | **Partial** | SHA-256 plan/decision hashing (`team3_remediation`), verification hashes (`verifier_agent`), and `orchestration/audit_agent.py` exist; full regulator-ready Evidence Vault export packs not built |
| **8. Obligation Graph & Compliance Fabric** | §3.1, §5 Layer 3–4 | **Not Started** | No unified graph (`Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline`) |
| **9. Privacy RAG (PRAG) & Dual-Rail Reasoning** | §3.1, Workstream 3 | **Not Started** | PII redaction, policy-based access control, and purpose-bound retrieval not yet implemented |
| **10. One-API-Key Surface & Experience Layer** | §5 Layer 1, §6 | **Partial** | Unified FastAPI server + tenant header (`X-Tenant-ID`); API-key auth, SDK (`watch`, `check`, `explain`, `map`, `remediate`, `evidence`, `kyc`, `vendor`), Slack/Teams & unified Console not built |
| **11. KYC / V-CIP / AML Wedge** | §7 | **Not Started** | Dedicated `complyr.kyc()` module (V-CIP liveness/geo-tag checks, AML scenario library, sanctions orchestration) not built |
| **12. Six Strategic Enterprise Additions** | §8.1–8.6 | **Not Started** | Atlas Intake, Market Standard, Assurance Portal, Sovereign BYOC, Lending Connectors, Shadow Run not built |

---

## What Is Done (Detailed)

### 1. Unified FastAPI App, Alembic Migrations & Multi-Tenancy (`app/main.py`, `app/db.py`, `alembic/`)
- **Single API entrypoint (`app/main.py`):** Mounts Semantic Diff (`/diff/*`), Verifier (`/v1/verify*`, `/v1/verifications/*`), Remediation (`/v1/compliance/remediate*`), Orchestration (`orchestration/api.py`), Ingestion (`/crawl`, `/documents*`, `/search`, `/failures*`, `/quality-review`), and Pipeline (`/pipeline/trigger`, `/pipeline/runs`).
- **Tenancy middleware:** Extracts `X-Tenant-ID` (default `"default"`) into `request.state.tenant_id` for Verifier and Remediation endpoints.
- **Alembic migrations (`alembic/versions/0001_initial_schema.py`):** Replaced `Base.metadata.create_all` and ad-hoc `ALTER TABLE` statements with versioned Alembic migrations run on startup (`init_db()`), managing all 11 tables (`documents`, `document_versions`, `text_chunks`, `ingestion_failures`, `semantic_diff_jobs`, `semantic_diff_items`, `tenant_entities`, `verification_records`, `remediation_plans`, `remediation_decisions`, `pipeline_runs`).

### 2. Regulatory Ingestion Agent (`app/crawler.py`, `app/extract.py`, `app/tasks.py`)
- Crawls four RBI sources daily at 2:00 AM IST via Celery Beat or on-demand via `POST /crawl` (`rbi_notifications_rss`, `rbi_notifications`, `rbi_master_directions`, `rbi_nbfc_notifications`), with CAPTCHA/human-verification detection.
- Deduplicates PDFs via SHA-256 hashes, stores immutable originals on disk (`DOCUMENT_STORAGE_DIR`), extracts text with PyMuPDF + Tesseract OCR fallback (`< 30` chars), records per-page `page_quality` signals (`< 80` chars flagged), and indexes chunks in PostgreSQL `TSVECTOR` GIN search.
- Supports failure retry/resolve (`/failures/*`) and offline PDF/CSV import (`app/local_import.py`).

### 3. Semantic Differentiator Agent (`app/semantic_diff/`)
- Compares any two `DocumentVersion` records (or scoped page ranges) using **Nemotron-70B** (`NVIDIA_API_KEY`) with automatic fallback to a deterministic heuristic parser.
- Classifies 7 change categories (`NEW_OBLIGATION`, `PROHIBITED_ACTION`, `THRESHOLD_CHANGE`, `MODALITY_CHANGE`, `DEFINITION_CHANGE`, `RELAXATION_OR_REMOVAL`, `DEADLINE_CHANGE`) and modality shifts, grounded to exact character offsets and page citations (`test_engine.py`: 33 tests).

### 4. Applicability & Impact Sidecar (`Applicability-Agent/`)
- Containerized sidecar service (`applicability:8001` in `docker-compose.yml`) with its own FastAPI + SQLite + Jinja2 console.
- Evaluates document-scope and clause-level applicability against `NBFCProfile` attributes (SBR layer Base/Middle/Upper, products, journeys, outsourcing), maps operational impact, and exposes `/api/regulatory-updates/ingest` and `/api/assessments`.

### 5. Verifier Agent & PostgreSQL Adapters (`verifier_agent/verifier/`)
- Enforces **Principle #1: Grounded or silent** via deterministic checks (document status, clause existence, quote matching, forbidden claims, cohort k-anonymity `>= 10`, tenant entity scope, profile applicability, evidence hashes) and LLM claim decomposition + entailment.
- Wired in `verifier_agent/verifier/ports.py` with real adapters:
  - `PostgresCorpusRepo` (`get_document`, `get_clause` against `documents`, `document_versions`, `text_chunks`)
  - `PostgresTenantGraphRepo` (`entity_exists` against `tenant_entities`)
  - `PostgresVerificationStore` (`save`, `get` against `verification_records`)
  - `NemotronLLMClient` (`complete_json` via `openai.AsyncOpenAI`)
- Verified by 25 unit tests in `verifier_agent/tests/test_verifier.py`.

### 6. Remediation & Human Review Agents (`team3_remediation/`)
- Generates `PolicyRedline` diffs, `ControlSpecification` entries, `EngineeringTicket` payloads (Jira/ServiceNow), `ComplianceTestCase` QA specs, and `VendorQuestionnaireItem` questionnaires.
- Enforces risk/confidence human-review quorums (`confidence < 0.80` blocked; `HIGH`/`CRITICAL` requires `CHIEF_RISK_OFFICER` + `GENERAL_COUNSEL` + `HEAD_OF_COMPLIANCE`; `MEDIUM` requires `COMPLIANCE_MANAGER`; `LOW` auto-approved) with SHA-256 audit hashes and HTML dossier export.
- Persisted to PostgreSQL (`remediation_plans`, `remediation_decisions`) via `team3_remediation/store.py` (5 unit tests in `team3_remediation/test_remediation.py`).

### 7. Automated End-to-End Pipeline (`app/pipeline.py`, `app/tasks.py`)
- When `process_pdf_content()` ingests a new version (`AUTO_PIPELINE_ENABLED=true`), it enqueues `app.tasks.run_compliance_pipeline_task` to run **Ingestion → Semantic Diff → Applicability & Impact (sidecar) → Verifier → Remediation & Human Review**, persisting full execution traces in `pipeline_runs`.

---

## What Is Left (Detailed Roadmap)

### A. Core Platform Capabilities (§3, §5, §6, §7)
1. **Canonical Obligation Graph & Compliance Fabric:** Build the structured graph (`Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline`) and living customer compliance state (policies, journeys, vendors, consent logs, data flows, tickets, approvals).
2. **Privacy RAG (PRAG) & Dual-Rail Reasoning:** Implement PII redaction, policy-based access control, and purpose-bound retrieval separating customer data from regulatory corpus reasoning, plus the dual-rail reasoning pipeline.
3. **One-API-Key Experience Layer & SDK:** Replace header-only `X-Tenant-ID` with API-key authentication/RBAC, build the unified `/v1/` SDK (`watch()`, `check()`, `explain()`, `map()`, `remediate()`, `evidence()`, `kyc()`, `vendor()`), unified customer Console, and Slack/Teams/mobile approval flows.
4. **KYC, V-CIP & AML Wedge (`complyr.kyc()`):** Build regulation-aware KYC journey mapping, V-CIP control assurance (geo-tagging, timestamps, liveness/spoof detection, face matching, concurrent audit), risk-based periodic review, PMLA-aligned AML scenario library, sanctions/adverse media orchestration, KYC drift detection, and regulator-ready case files.
5. **Continuous Vendor Risk (`complyr.vendor()`):** Continuous monitoring of LSPs, digital lending apps, cloud providers, collections agencies, and KYC vendors.
6. **Audit Agent & Immutable Evidence Vault:** Full hash-logged Evidence Vault with one-click regulator/board/statutory-audit evidence pack exports.
7. **Expanded Regulatory Corpus:** Add crawlers/parsers for PMLA rules, DPDP guidance, FATF updates, MCA, SEBI, RBI FAQs, draft directions, and press releases.

### B. Six Strategic Enterprise Additions (§8.1–8.6)
8. **Complyr Atlas Intake Layer:** Document-to-graph ETL (OCR, layout parsing, clause extraction, vision agents) for messy Excel risk registers, SharePoint folders, PDF contracts, SOPs, and LOS/LMS exports with confidence scoring and batch human validation.
9. **Complyr Market Standard (Peer Benchmarking):** Opt-in, anonymized cohort adoption insights with strict k-anonymity (`>= 10–15` NBFCs) separating RBI text, market practice, and AI guidance.
10. **Complyr Assurance Portal (Audit Access):** Read-only, time-bound, least-privilege portal for auditors, counsel, board committees, and inspectors with sampling, exception review, and regulator-ready export mode.
11. **Sovereign Deployment (BYOC & Private Models):** Containerized tiers (Complyr Cloud, India VPC, BYOC/on-prem, Hybrid default) using localized open models (e.g., Llama 3, Gemma 2).
12. **Native Lending Connectors:** SharePoint/GDrive/S3/Azure Blob, Excel/CSV importers, Nucleus FinnOne/Lentra/Salesforce FSC, Karza/Signzy/Perfios/IDfy, Jira/ServiceNow/Zendesk, and Databricks/Snowflake/BigQuery.
13. **Complyr Shadow Run (90-Day POC) & Scorecard:** Silent background comparison mode generating CRO Shadow Scorecards (coverage vs. human team, missed items, false positives/negatives, human correction rate, evidence completeness).

### C. Production Hardening & Quality Telemetry (§11.1, §12)
14. **Quality metrics & observability:** Automated reporting of citation coverage, precision/recall, time-to-first-impact, human correction rate, evidence completeness, and latency/cost per check.
15. **Infrastructure hardening:** Replace local PDF storage with S3-compatible object storage, add conditional HTTP fetching (`ETag`/`If-Modified-Since`), secrets management, and CI/CD test pipelines.

---

## Running Locally

```powershell
Copy-Item .env.example .env
# Optional: set NVIDIA_API_KEY in .env for Nemotron-70B semantic diffing & Verifier LLM checks
docker compose up --build -d
```

- **Unified API (Ingestion, Diff, Verifier, Remediation, Pipeline):** `http://localhost:8000/docs`
- **Applicability Sidecar UI & API:** `http://localhost:8001`
- **Manual PDF import (if RBI blocks automated download):**
  ```powershell
  docker compose exec worker python -m app.local_import `
    --source-url "https://rbidocs.rbi.org.in/..." `
    --title "Document title" /incoming/filename.pdf
  ```
- **Standalone unit tests (host Python):**
  ```powershell
  pytest verifier_agent/tests/test_verifier.py team3_remediation/test_remediation.py -v
  ```
