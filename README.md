# Complyr — The Compliance Operating System for Indian NBFCs

Complyr is an AI-native, API-first **Regulatory Change to Control** platform for Indian Non-Banking Financial Companies (NBFCs). It continuously ingests Reserve Bank of India (RBI) circulars, Master Directions, and notifications, detects semantic changes in regulatory obligations, determines NBFC-specific applicability and operational impact, verifies every claim against cited source spans ("grounded or silent"), and produces executable, human-approved remediation plans and hash-logged audit evidence.

All six cohort PRs (#1–#6) and **Core Integration & Wiring** are on `main`. This README documents **how much is done** and **what is left to be done** against the *Complyr v1.0 Product Specification (November 2026)*.

---

## Overall Progress Snapshot

| Area (Spec Reference) | Status | Notes |
|---|---|---|
| **Multi-Agent Core** (§5.1: Ingestion, Semantic Diff, Applicability, Impact, Verifier, Remediation, Human Review, Audit) | **Core Complete** | All agents implemented and unified under `app/main.py` (+ `Applicability-Agent` sidecar); `AuditAgent` currently produces workflow evidence manifests rather than full regulator-ready export packs |
| **Core Integration & Wiring** | **Done** | Unified FastAPI entrypoint, Alembic PostgreSQL migrations (11 tables), `X-Tenant-ID` middleware, Postgres/Nemotron adapters, sidecar Docker Compose, and E2E Celery pipeline |
| **Two-Tier Orchestration** (`orchestration/`) | **Done** | LangGraph regulatory + assessment workflows with bounded Jev decision gates, bearer/tenant checks, and SHA-256 audit manifests |
| **Canonical Obligation Graph & Compliance Fabric** (§3.1, §5 L3–L4) | **Not Started** | No unified graph (`Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline`) or living customer compliance state |
| **Privacy RAG (PRAG) & Dual-Rail Reasoning** (§3.1, WS3) | **Not Started** | Tenant header & entity scope exist, but PII redaction, policy-based access control, and purpose-bound retrieval are not built |
| **One-API-Key Surface, SDK & Console** (§5 L1, §6) | **Partial** | Agent REST endpoints are live; unified API-key auth, `watch()`/`check()`/`explain()`/`map()`/`remediate()`/`evidence()`/`kyc()`/`vendor()` SDK, unified Console, Slack/Teams & mobile approvals remain |
| **KYC / V-CIP / AML Wedge** (§7) | **Not Started** | Only represented as demo scenarios in `team3_remediation`; dedicated `complyr.kyc()` engine not built |
| **Six Strategic Enterprise Additions** (§8.1–8.6) | **Not Started** | Atlas Intake, Market Standard, Assurance Portal, Sovereign BYOC, Native Lending Connectors, and 90-Day Shadow Run remain |
| **Expanded Sources & Production Hardening** (§3.1, §11.1, §12) | **Not Started** | Non-RBI sources (PMLA, DPDP, FATF, MCA, SEBI), S3 storage, quality telemetry, and CI/CD remain |

---

## What Is Done (Detailed)

### 1. Unified API, Alembic Migrations & Multi-Tenancy (`app/main.py`, `app/db.py`, `alembic/`)
- **Single FastAPI entrypoint (`app/main.py`):** Mounts Semantic Diff (`/diff/*`), Verifier (`/v1/verify*`, `/v1/verifications/*`), Remediation (`/v1/compliance/remediate*`), Orchestration (`/v1/orchestration/*`), Ingestion (`/crawl`, `/documents*`, `/search`, `/failures*`, `/quality-review`), and Pipeline (`/pipeline/trigger`, `/pipeline/runs`).
- **Tenancy middleware:** Extracts `X-Tenant-ID` (default `"default"`) into `request.state.tenant_id`.
- **Alembic migrations (`alembic/versions/0001_initial_schema.py`):** Versioned migrations run on startup (`init_db()`), managing 11 PostgreSQL tables: `documents`, `document_versions`, `text_chunks`, `ingestion_failures`, `semantic_diff_jobs`, `semantic_diff_items`, `tenant_entities`, `verification_records`, `remediation_plans`, `remediation_decisions`, and `pipeline_runs`.

### 2. Regulatory Ingestion Agent (`app/crawler.py`, `app/extract.py`, `app/local_import.py`, `app/tasks.py`)
- Crawls four RBI sources daily at 2:00 AM IST via Celery Beat or on-demand via `POST /crawl` (`rbi_notifications_rss`, `rbi_notifications`, `rbi_master_directions`, `rbi_nbfc_notifications`), with CAPTCHA/human-verification detection.
- Deduplicates PDFs via SHA-256 hashes, stores immutable originals on disk (`DOCUMENT_STORAGE_DIR`), extracts text with PyMuPDF + Tesseract OCR fallback (`< 30` chars), records per-page `page_quality` signals (`< 80` chars flagged), and indexes chunks in PostgreSQL `TSVECTOR` GIN search.
- Supports failure retry/resolve (`/failures/*`) and offline PDF/CSV import (`incoming/`).

### 3. Semantic Differentiator Agent (`app/semantic_diff/`)
- Compares any two `DocumentVersion` records (or scoped page ranges) using **Nemotron-70B** (`NVIDIA_API_KEY`) with automatic fallback to a deterministic heuristic parser.
- Classifies 7 change categories (`NEW_OBLIGATION`, `PROHIBITED_ACTION`, `THRESHOLD_CHANGE`, `MODALITY_CHANGE`, `DEFINITION_CHANGE`, `RELAXATION_OR_REMOVAL`, `DEADLINE_CHANGE`) and modality shifts, grounded to exact character offsets and page citations (`app/semantic_diff/test_engine.py`: 33 tests).

### 4. Applicability & Impact Sidecar (`Applicability-Agent/`)
- Containerized sidecar service (`applicability:8001` in `docker-compose.yml`) with FastAPI + SQLite + Jinja2 console.
- Evaluates document-scope and clause-level applicability against `NBFCProfile` attributes (SBR layer Base/Middle/Upper, products, journeys, outsourcing), maps operational impact, and exposes `/api/regulatory-updates/ingest` and `/api/assessments`.

### 5. Verifier Agent & PostgreSQL Adapters (`verifier_agent/verifier/`)
- Enforces **Principle #1: Grounded or silent** via deterministic checks (document status, clause existence, quote matching, forbidden claims, cohort k-anonymity `>= 10`, tenant entity scope, profile applicability, evidence hashes) and LLM claim decomposition + entailment.
- Wired in `verifier_agent/verifier/ports.py` with PostgreSQL and LLM adapters:
  - `PostgresCorpusRepo` (`get_document`, `get_clause` against `documents`, `document_versions`, `text_chunks`)
  - `PostgresTenantGraphRepo` (`entity_exists` against `tenant_entities`)
  - `PostgresVerificationStore` (`save`, `get` against `verification_records`)
  - `NemotronLLMClient` (`complete_json` via `openai.AsyncOpenAI`)
- Verified by 25 unit tests in `verifier_agent/tests/test_verifier.py`.

### 6. Remediation & Human Review Agents (`team3_remediation/`)
- Generates `PolicyRedline` diffs, `ControlSpecification` entries, `EngineeringTicket` payloads (Jira/ServiceNow), `ComplianceTestCase` QA specs, and `VendorQuestionnaireItem` questionnaires.
- Enforces risk/confidence human-review quorums (`confidence < 0.80` blocked; `HIGH`/`CRITICAL` requires `CHIEF_RISK_OFFICER` + `GENERAL_COUNSEL` + `HEAD_OF_COMPLIANCE`; `MEDIUM` requires `COMPLIANCE_MANAGER`; `LOW` auto-approved) with SHA-256 audit hashes and HTML dossier export.
- Persisted to PostgreSQL (`remediation_plans`, `remediation_decisions`) via `team3_remediation/store.py` (5 unit tests in `team3_remediation/test_remediation.py`).

### 7. Two-Tier Orchestration & End-to-End Celery Pipeline (`orchestration/`, `app/pipeline.py`)
- **`orchestration/` (PR #6):** LangGraph-backed two-tier workflows (`/v1/orchestration/regulatory`, `/v1/orchestration/assessments`, resume/audit endpoints) with bearer-token and `X-Tenant-ID` boundary checks, bounded Jev decision gates (`decision_gate.py`), and `AuditAgent` (`audit_agent.py`) producing SHA-256 evidence manifests (`tests/test_orchestration.py`).
- **`app/pipeline.py`:** Automatically enqueues `run_compliance_pipeline_task` when `process_pdf_content()` ingests a new version (`AUTO_PIPELINE_ENABLED=true`), chaining **Ingestion → Semantic Diff → Applicability & Impact (sidecar) → Verifier → Remediation & Human Review** and logging execution traces in `pipeline_runs`.

---

## What Is Left To Be Done (Detailed Roadmap)

### A. Core Platform Capabilities (§3, §5, §6, §7)
1. **Canonical Obligation Graph & Compliance Fabric:** Build the structured graph schema (`Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline`) and the customer's living compliance fabric (policies, customer journeys, vendors, consent logs, data flows, tickets, approvals).
2. **Privacy RAG (PRAG) & Dual-Rail Reasoning:** Implement PII redaction, policy-based access control, and purpose-bound retrieval separating customer data from regulatory corpus reasoning, plus the dual-rail reasoning pipeline (Rail 1: authoritative regulatory text + internal evidence; Rail 2: reasoning + impact analysis).
3. **One-API-Key Experience Layer & SDK:** Replace header-only `X-Tenant-ID` / stub bearer checks with full API-key authentication & RBAC, build the unified `/v1/` SDK (`complyr.watch()`, `check()`, `explain()`, `map()`, `remediate()`, `evidence()`, `kyc()`, `vendor()`), unified customer Console, Slack/Teams integrations, and mobile reviewer approvals.
4. **KYC, V-CIP & AML Wedge (`complyr.kyc()`):** Build regulation-aware KYC journey mapping, V-CIP control assurance (secure infrastructure, geo-tagging, timestamps, liveness/spoof detection, face matching, concurrent audit, forged identity reporting), risk-based periodic review recalculation, PMLA-aligned AML scenario library, sanctions/adverse media orchestration, KYC drift detection, and regulator-ready case files.
5. **Continuous Vendor Risk (`complyr.vendor()`):** Continuous monitoring of LSPs, digital lending apps, cloud providers, collections agencies, and KYC vendors.
6. **Full Audit Agent & Immutable Evidence Vault:** Expand `AuditAgent` manifests into a persistent, timestamped, hash-logged Evidence Vault with one-click regulator/board/statutory-audit evidence pack exports.
7. **Expanded Regulatory Corpus:** Add crawlers/parsers beyond RBI for PMLA rules, DPDP guidance, FATF updates, MCA, SEBI, plus RBI FAQs, draft directions, and press releases.

### B. Six Strategic Enterprise Additions (§8.1–8.6)
8. **Complyr Atlas Intake Layer:** Document-to-graph ETL pipeline (OCR, layout-aware parsing, clause extraction, vision agents for screenshots/scans) ingesting Excel risk registers, SharePoint folders, PDF contracts, SOPs, board policies, and LOS/LMS exports with confidence scoring and batch human validation.
9. **Complyr Market Standard (Peer Benchmarking):** Opt-in, anonymized cohort adoption insights with strict k-anonymity (`>= 10–15` NBFCs per cohort), visibly separating regulatory text, peer market practice, and AI recommendations.
10. **Complyr Assurance Portal (Audit Access):** Read-only, time-bound, least-privilege portal for statutory auditors, internal audit, external counsel, board committees, and inspectors with sampling, exception review, immutable audit logs, and regulator-ready export mode.
11. **Sovereign Deployment (BYOC & Private Models):** Containerized tiers (Complyr Cloud, India VPC, BYOC/on-prem, Hybrid default) using localized open models (e.g., Llama 3, Gemma 2) so no customer PII, contracts, policies, or evidence leaves the approved boundary.
12. **Native Lending Connectors (sequenced):**
    - Document stores: SharePoint, Google Drive, Amazon S3, Azure Blob.
    - Importers: Excel / CSV / risk register importers.
    - Lending core: Nucleus FinnOne, Lentra, Salesforce Financial Services Cloud.
    - KYC/Fraud: Karza, Signzy, Perfios, IDfy.
    - Ticketing & Data: Jira, ServiceNow, Zendesk, Databricks, Snowflake, BigQuery.
13. **Complyr Shadow Run (90-Day POC) & Scorecard:** Silent background comparison mode generating CRO Shadow Scorecards (changes detected, time to first impact assessment, coverage vs. human team, missed items, false positives/negatives, human correction rate, evidence completeness).

### C. Production Hardening & Quality Telemetry (§11.1, §12)
14. **Quality metrics & observability:** Automated reporting of citation coverage, precision/recall of change detection and applicability, time-to-first-impact, human correction rate, evidence completeness per mapped control, and latency/cost per check.
15. **Infrastructure hardening:** Replace local PDF storage with S3-compatible object storage, add conditional HTTP fetching (`ETag`/`If-Modified-Since`), rate-limiting, secrets management, and CI/CD test pipelines across all modules.

---

## Running Locally

```powershell
Copy-Item .env.example .env
# Optional: set NVIDIA_API_KEY in .env for Nemotron-70B semantic diffing & Verifier LLM checks
docker compose up --build -d
```

- **Unified API (Ingestion, Diff, Verifier, Remediation, Orchestration, Pipeline):** `http://localhost:8000/docs`
- **Applicability Sidecar UI & API:** `http://localhost:8001`
- **Manual PDF import (if RBI returns a verification page):**
  ```powershell
  docker compose exec worker python -m app.local_import `
    --source-url "https://rbidocs.rbi.org.in/..." `
    --title "Document title" /incoming/filename.pdf
  ```
- **Unit tests (host Python):**
  ```powershell
  pytest verifier_agent/tests/test_verifier.py team3_remediation/test_remediation.py tests/test_orchestration.py -v
  ```
