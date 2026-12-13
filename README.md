# Complyr — The Compliance Operating System for Indian NBFCs

Complyr is an AI-native, API-first **Regulatory Change to Control** platform for Indian Non-Banking Financial Companies (NBFCs). It continuously ingests Reserve Bank of India (RBI) circulars, Master Directions, and notifications, detects semantic changes in regulatory obligations, determines NBFC-specific applicability and operational impact, verifies every claim against cited source spans ("grounded or silent"), and produces executable, human-approved remediation plans and immutable audit evidence.

All five initial cohort PRs (#1–#5) are merged into `main`. This README documents **what is built and working today** versus **what remains** against the *Complyr v1.0 Product Specification (November 2026)*.

---

## Status Summary

| Workstream / Component | Spec Reference | Current State | Integration Status |
|---|---|---|---|
| **1. Ingestion Agent** (`app/`) | §5.1.1, Workstream 1 | **Done** | Wired in `app/main.py` & `app/db.py` (Docker) |
| **2. Semantic Diff Agent** (`app/semantic_diff/`) | §5.1.2, Workstream 2 | **Done** | Wired in `app/main.py` (`/diff/*`) & `app/db.py` |
| **3. Applicability & Impact Agents** (`Applicability-Agent/`) | §5.1.3–4, Workstream 2 | **Done (v1)** | Standalone FastAPI + SQLite + Jinja2 UI (not yet wired to main Postgres/API) |
| **4. Verifier Agent** (`verifier_agent/`) | §5.1.5, Workstream 3 | **Done (core)** | Standalone router + protocol ports (needs Postgres `CorpusRepo` / `TenantGraphRepo` adapters & mounting) |
| **5. Remediation & Human Review Agents** (`team3_remediation/`) | §5.1.6 & §5.1.8 | **Done (core)** | Standalone router + in-memory store (needs DB persistence & mounting into `app/main.py`) |
| **6. Audit Agent & Evidence Vault** | §5.1.7, Workstream 5 | **Partial** | SHA-256 plan/decision hashing exists in `team3_remediation/human_review.py`; full regulator-ready Evidence Vault & export packs not built |
| **7. Obligation Graph & Compliance Fabric** | §3.1, §5 Layer 3–4 | **Not Started** | No unified graph (`Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline`) |
| **8. Privacy RAG (PRAG) & Dual-Rail Reasoning** | §3.1, Workstream 3 | **Not Started** | Tenant isolation, PII redaction, and purpose-bound retrieval not yet implemented |
| **9. One-API-Key Surface & Experience Layer** | §5 Layer 1, §6 | **Partial** | Individual agent endpoints exist; unified `check()`, `watch()`, `explain()`, `map()`, `remediate()`, `evidence()`, `kyc()`, `vendor()`, SDK, Slack/Teams & console not built |
| **10. KYC / V-CIP / AML Wedge** | §7 | **Not Started** | Only covered as demo scenarios in `team3_remediation`; dedicated `complyr.kyc()` module not built |
| **11. Six Strategic Enterprise Additions** | §8.1–8.6 | **Not Started** | Atlas Intake, Market Standard, Assurance Portal, Sovereign BYOC, Lending Connectors, Shadow Run not built |

---

## What Is Done (Detailed)

### 1. Regulatory Ingestion Agent (`app/`) — Merged & Live
Runs via Docker Compose (`api`, `worker`, `beat`, `postgres`, `redis`) and exposes FastAPI endpoints in `app/main.py`:
- **Scheduled & manual crawling (`app/crawler.py`, `app/tasks.py`, `app/celery_app.py`):** Crawls four RBI sources (`rbi_notifications_rss`, `rbi_notifications`, `rbi_master_directions`, `rbi_nbfc_notifications`) daily at 2:00 AM IST via Celery Beat or on-demand via `POST /crawl`. Detects RBI human-verification / CAPTCHA blocks cleanly without crashing the run.
- **Versioned canonical store (`app/models.py`, `app/storage.py`, `app/db.py`):** Stores immutable original PDFs on disk (`DOCUMENT_STORAGE_DIR`) keyed by `document_id` and `sha256`. Deduplicates unchanged PDFs across crawls while tracking new versions in `document_versions`.
- **PDF extraction, OCR & quality signals (`app/extract.py`, `app/quality_backfill.py`):** Extracts text with PyMuPDF (`NFKC` normalization) and falls back page-by-page to Tesseract OCR when extracted text is `< 30` chars. Records per-page `page_quality` (`character_count`, `ocr_used`, `low_text` when `< 80` chars) exposed via `GET /documents/{id}/versions/{vid}/quality` and `GET /quality-review`.
- **Citation-ready indexing & search:** Splits text into chunks with `page_number`, `section_heading`, `char_start`, `char_end`, and PostgreSQL `TSVECTOR` GIN index (`GET /search?q=...`).
- **Failure recovery & manual import (`app/local_import.py`):** Persists download/extraction failures in `ingestion_failures` with `GET /failures`, `POST /failures/{id}/retry`, and `POST /failures/{id}/resolve`. Supports offline single-PDF and bulk `incoming/manifest.csv` imports.

### 2. Semantic Differentiator Agent (`app/semantic_diff/`) — Merged & Live
Mounted at `/diff` in `app/main.py` (`POST /diff/compare`, `GET /diff/jobs`, `GET /diff/jobs/{job_id}`) with `semantic_diff_jobs` and `semantic_diff_items` tables registered in `app/db.py`:
- **Clause-level legal change detection (`app/semantic_diff/engine.py`):** Compares any two `DocumentVersion` records (or scoped page ranges) using **Nemotron-70B** (`NVIDIA_API_KEY` / `NVIDIA_BASE_URL`) with automatic fallback to a deterministic heuristic parser when no API key is configured or model output fails validation.
- **Seven change categories & modality shifts (`app/semantic_diff/schemas.py`):** Classifies `NEW_OBLIGATION`, `PROHIBITED_ACTION`, `THRESHOLD_CHANGE`, `MODALITY_CHANGE`, `DEFINITION_CHANGE`, `RELAXATION_OR_REMOVAL`, and `DEADLINE_CHANGE`, along with modality shifts (`DISCRETIONARY_TO_MANDATORY`, etc.).
- **Conservative alignment & citation grounding (`app/semantic_diff/quality.py`):** Aligns clauses via exact equivalence, heading match, and unambiguous sequence matching; locates exact character spans (`base_char_start/end`, `new_char_start/end`) and page numbers from ingestion chunks; flags uncertain alignments, unmatched provisions, or heuristic runs with `requires_human_review = True`.
- **Tests:** 33-test regression suite in `app/semantic_diff/test_engine.py`.

### 3. Applicability & Impact Agents (`Applicability-Agent/`) — Merged (Standalone)
Implemented as a self-contained FastAPI + SQLite + Jinja2 web application (`Applicability-Agent/web/app.py`, `run.py`):
- **Applicability Agent (`compli_core/agent3_applicability/engine.py`):** Evaluates RBI regulations against `NBFCProfile` attributes (Scale-Based Regulation layer: Base / Middle / Upper, deposit-taking status, asset size, products, digital lending / LSP usage, customer type) at both document-scope and clause-level, returning `ClauseEvidence`, confidence scores, missing-info flags, and human-review triggers for draft/consultation papers.
- **Impact Agent (`compli_core/agent4_impact/engine.py`):** Maps applicable clauses to affected products, customer journeys, internal policies, controls, vendors, and reporting workflows.
- **Decision Engine, Traceability & UI (`compli_core/decision_engine/`, `compli_core/pipeline/traceability.py`, `web/templates/`):** Full 15-template web console, seed data, PDF text extraction (`compli_core/utils/pdf_extractor.py`), and 7 test files under `Applicability-Agent/tests/`.

### 4. Verifier Agent (`verifier_agent/`) — Merged (Standalone)
Enforces **Principle #1: Grounded or silent** (`verifier_agent/verifier/agent.py`):
- **Layer 1 — Deterministic checks (`deterministic.py`):** Verifies citations against `CorpusRepo` (document existence, `superseded`/`withdrawn` status, clause existence, fuzzy quote matching), rejects forbidden claims (e.g., claiming RBI endorsement or zero hallucinations), enforces k-anonymity floor (`min_cohort_size = 10`) on market practice insights, checks tenant entity isolation via `TenantGraphRepo`, checks clause-to-NBFC-profile applicability, and validates evidence hashes/timestamps.
- **Layer 2 — LLM claim decomposition & entailment (`llm_checks.py`):** Splits output into atomic `regulatory` and `tenant_fact` claims and entails each against the cited source passage.
- **Verdict & repair loop (`schemas.py`, `router.py`):** Produces `VerificationResult` (`verified`, `partially_verified`, `needs_human`, `failed`), `citation_coverage`, `confidence`, and `sha256`. Exposes `/v1/verify`, `/v1/verify/citations`, `/v1/verify/claims`, and `/v1/verifications/{id}` behind abstract `CorpusRepo` / `TenantGraphRepo` / `LLMClient` ports (`ports.py`). Includes `tests/test_verifier.py` and `demo.py`.

### 5. Remediation & Human Review Agents (`team3_remediation/`) — Merged (Standalone)
Translates verified impact gaps into executable actions (`team3_remediation/remediation_agent.py`, `human_review.py`, `api.py`, `workflow_graph.py`):
- **Artifact generation:** Produces `PolicyRedline` diffs with RBI citations (T23), `ControlSpecification` entries, `EngineeringTicket` payloads for Jira/ServiceNow (T24), `ComplianceTestCase` QA specs (T24), and `VendorQuestionnaireItem` due-diligence items (T25).
- **Risk- & confidence-gated human review (`HumanReviewAgent`):**
  - `confidence < 0.80` → `BLOCKED_LOW_CONFIDENCE` (approval blocked).
  - `HIGH` / `CRITICAL` risk & `confidence >= 0.85` → Requires quorum of `CHIEF_RISK_OFFICER`, `GENERAL_COUNSEL`, and `HEAD_OF_COMPLIANCE`.
  - `MEDIUM` risk or `0.80 <= confidence < 0.85` → Requires `COMPLIANCE_MANAGER`.
  - `LOW` risk → Auto-approved.
- **Tamper-evident audit trail & dossier:** Computes SHA-256 plan and decision signature hashes, supports `CHANGES_REQUESTED` iteration loops, and exports an HTML/Word-compatible redline dossier (`test_remediation.py`).

---

## What Is Left (Detailed Roadmap)

### A. Core Integration & Wiring (Immediate Priority)
1. **Unify `app/main.py` & `app/db.py`:**
   - Mount `verifier_agent/verifier/router.py` and `team3_remediation/api.py` (converted to `APIRouter`) into `app/main.py`.
   - Migrate `team3_remediation` from in-memory `PLANS_DB` to PostgreSQL tables.
   - Either integrate `Applicability-Agent` (`compli_core`) into `app/` with shared PostgreSQL models or wire it cleanly as a sidecar service.
   - Replace `Base.metadata.create_all` / ad-hoc `ALTER TABLE` statements with **Alembic** migrations.
2. **Implement Verifier Postgres Adapters:**
   - Implement `CorpusRepo` (`get_document`, `get_clause`) and `TenantGraphRepo` (`entity_exists`) in `verifier_agent/verifier/ports.py` against `documents`, `document_versions`, `text_chunks`, and tenant graph tables, plus a real `LLMClient` adapter.
3. **End-to-End Multi-Agent Pipeline:**
   - Wire `Ingestion` → `Semantic Diff` → `Applicability` → `Impact` → `Verifier` → `Remediation` → `Human Review` as an automated Celery workflow triggered whenever a new regulatory version is ingested.

### B. Missing Core Intelligence & Product Surface (§3, §5, §6, §7)
4. **Canonical Obligation Graph & Compliance Fabric:**
   - Build the structured graph schema linking `Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline` and the customer's living compliance state (policies, journeys, vendors, consent logs, data flows, tickets, approvals).
5. **Privacy RAG (PRAG) & Dual-Rail Reasoning:**
   - Implement strict tenant isolation, PII redaction, policy-based access control, and purpose-bound retrieval so customer data and internal policies remain segregated from regulatory corpus reasoning.
   - Build the dual-rail reasoning pipeline (Rail 1: authoritative regulatory text + internal evidence; Rail 2: reasoning + impact analysis) gated by the Verifier Agent.
6. **One-API-Key Experience Layer & SDK:**
   - Build API-key auth, multi-tenancy middleware, and the unified `/v1/` endpoints and Python/REST SDK: `complyr.watch()`, `complyr.check()`, `complyr.explain()`, `complyr.map()`, `complyr.remediate()`, `complyr.evidence()`, `complyr.kyc()`, and `complyr.vendor()`.
   - Build the unified customer Console, Slack/Teams notifications, and mobile approval flows.
7. **KYC, V-CIP & AML Wedge (`complyr.kyc()`):**
   - Build regulation-aware KYC journey mapping, V-CIP control assurance (geo-tagging, timestamps, liveness/spoof detection, face matching, concurrent audit, forged identity reporting), risk-based periodic review recalculation, PMLA-aligned AML scenario library, sanctions/adverse media orchestration, KYC drift detection, and regulator-ready case files.
8. **Continuous Vendor Risk (`complyr.vendor()`):**
   - Continuous monitoring of LSPs, digital lending apps, cloud providers, collections agencies, and KYC vendors.
9. **Audit Agent & Immutable Evidence Vault:**
   - Build the hash-logged, timestamped Evidence Vault storing every answer, decision, approval, and system change with one-click regulator/board/statutory-audit evidence pack exports.
10. **Expanded Regulatory Corpus:**
    - Add crawlers/parsers beyond RBI for PMLA rules, DPDP guidance, FATF updates, MCA, and SEBI material, plus RBI FAQs, draft directions, and press releases.

### C. Six Strategic Enterprise Additions (§8.1–8.6)
11. **Complyr Atlas Intake Layer:** Document-to-graph ETL pipeline (OCR, layout-aware parsing, clause extraction, vision agents for screenshots) ingesting Excel risk registers, SharePoint folders, PDF contracts, SOPs, board policies, and LOS/LMS exports with confidence scoring and batch human validation.
12. **Complyr Market Standard (Peer Benchmarking):** Opt-in, anonymized cohort adoption insights with strict k-anonymity (minimum 10–15 NBFCs per cohort) and visible separation between RBI text, market practice, and AI recommendations.
13. **Complyr Assurance Portal (Audit Access):** Read-only, time-bound, least-privilege portal for statutory auditors, internal audit, external counsel, board committees, and inspectors with sampling, exception review, immutable audit logs, and regulator-ready export mode.
14. **Sovereign Deployment (BYOC & Private Models):** Containerized deployment tiers (Complyr Cloud, India VPC, BYOC/on-prem, Hybrid default) using localized open models (e.g., Llama 3, Gemma 2) so no customer PII, contracts, policies, or evidence leaves the approved boundary.
15. **Native Lending Connectors (sequenced):**
    - Document stores: SharePoint, Google Drive, Amazon S3, Azure Blob.
    - Importers: Excel / CSV / risk register importers.
    - Lending core: Nucleus FinnOne, Lentra, Salesforce Financial Services Cloud.
    - KYC/Fraud: Karza, Signzy, Perfios, IDfy.
    - Ticketing & Data: Jira, ServiceNow, Zendesk, Databricks, Snowflake, BigQuery.
16. **Complyr Shadow Run (90-Day POC) & Scorecard:** Silent background comparison mode generating CRO Shadow Scorecards (changes detected, time to first impact assessment, coverage vs. human team, missed items, false positives/negatives, human correction rate, evidence completeness).

### D. Production Hardening & Quality Telemetry (§11.1, §12)
17. **Quality metrics & observability:** Automated reporting of citation coverage, precision/recall of change detection and applicability, time-to-first-impact, human correction rate, evidence completeness, and latency/cost per check.
18. **Infrastructure hardening:** Replace local PDF storage with S3-compatible object storage, add rate-limiting, conditional HTTP fetching (`ETag`/`If-Modified-Since`), secrets management, and CI/CD test pipelines across all modules.

---

## Running What's Available Locally

### 1. Ingestion + Semantic Differentiator (Docker)
```powershell
Copy-Item .env.example .env
# Optional: set NVIDIA_API_KEY in .env for Nemotron-70B semantic diffing (falls back to heuristic parser otherwise)
docker compose up --build -d
```
- Swagger UI: **http://localhost:8000/docs**
- Trigger crawl: `POST /crawl`
- Manual PDF import (if RBI returns a verification page):
  ```powershell
  docker compose exec worker python -m app.local_import `
    --source-url "https://rbidocs.rbi.org.in/..." `
    --title "Document title" /incoming/filename.pdf
  ```

### 2. Standalone Agent Services & Tests
```powershell
# Applicability Agent UI (standalone SQLite)
Push-Location Applicability-Agent
python -m pip install -r requirements.txt
python -m uvicorn web.app:app --reload --port 8001
Pop-Location

# Verifier Agent API & tests
Push-Location verifier_agent
python -m uvicorn main:app --reload --port 8001
python -m pytest tests/test_verifier.py -v
Pop-Location

# Remediation Agent API & tests
python -m uvicorn team3_remediation.api:app --reload --port 8002
python -m pytest team3_remediation/test_remediation.py -v

# Semantic Diff unit tests
python -m pytest app/semantic_diff/test_engine.py -v
```

---

## Stack

- **API & Web:** FastAPI 0.115, Uvicorn, Jinja2
- **Async & Scheduling:** Celery 5.5 + Redis
- **Databases:** PostgreSQL (SQLAlchemy 2.0 + `TSVECTOR` FTS), SQLite (Applicability UI)
- **PDF & OCR:** PyMuPDF (`fitz`) + Tesseract OCR + Pillow
- **LLM:** NVIDIA Nemotron-70B (`openai` SDK)
- **Containers:** Docker & Docker Compose
# Regulatory & Assessment APIs (local initial implementation)

This module adds tenant-scoped regulation ingestion and compliance assessment APIs to the existing `app/main.py` FastAPI application. It reuses the existing PDF crawler, PDF normalization/OCR, PostgreSQL document/version/chunk tables, filesystem PDF storage, and verifier interfaces. New routes are mounted under `/v1`; Swagger UI remains at `/docs`.

## Architecture and storage

- `regulatory/app_ingestion_adapter.py` calls `app.crawler.process_pdf_content` and maps its stored rows into the API's regulation, clause, and obligation models. The existing files under `app/` that perform ingestion were not modified.
- `regulatory/corpus_adapter.py` implements the verifier corpus port using the actual `documents`, `document_versions`, and `text_chunks` tables, while restricting document references to the requesting tenant's registration.
- `regulatory/repositories.py` and `compliance` repositories keep regulation metadata, obligations, jobs, audits, and assessment results in process memory for this initial version.
- `compliance/applicability.py` selects obligations deterministically. `LocalRuleAssessmentGenerator` only uses stored text and exact citations. The local verifier accepts a regulatory claim only when its normalized wording appears in the cited source. Configure the existing Nemotron client for the existing verifier's LLM-backed claim checks.
- Extracted obligation candidates are not treated as applicable until their product, journey, customer, NBFC-layer, and outsourcing scope is explicitly confirmed (`scope_confirmed=true`). Unknown scope yields review rather than an applicability guess.
- Existing PDF bytes remain on disk and source text/chunks remain in PostgreSQL. New API job/result metadata is lost when the API process restarts; use durable repositories before production deployment.

New package layout:

```text
regulatory/   ingestion service/adapter, verifier corpus adapter, API, models, jobs, repositories
compliance/   deterministic applicability, assessment generator/service, verifier and retrieval API
app/main.py   existing FastAPI application; mounts the new routers
```

## Tenant and source-span assumptions

Endpoints read tenant identity only from `request.state.tenant_id`; request bodies and query parameters cannot select a tenant. The current development middleware fills that state from `X-Tenant-ID`. The authentication workstream should replace that development source with the authenticated user's tenant, as discussed.

Source spans use one-based PDF page numbers and zero-based, half-open Python character offsets into the normalized full text. Pages are joined with two newline characters. A chunk or obligation is exposed only when its text can be matched exactly to that normalized text; ambiguous or invalid legacy offsets are omitted. The existing PDF chunker can emit imperfect offsets around trimmed chunk boundaries, so those records may be omitted.

## Versioning, jobs, and verification

The RBI crawler discovers documents from the configured RBI sources, downloads and extracts PDFs, and stores document versions in PostgreSQL. When `AUTO_PIPELINE_ENABLED` is on, each newly stored version queues the existing downstream pipeline: semantic diff (when a prior version exists), the Applicability Agent sidecar, verifier, then remediation and human review when a change or impact is found. The daily Celery Beat schedule runs at 2:00 AM IST. The ingestion API starts this same crawler; it does not accept a separate PDF or URL.

`POST /v1/regulations/ingestions` returns a Celery task ID. Its status endpoint reports the queue state and the crawler's final summary; per-stage percentages are not currently reported. Regulation lookup endpoints map already stored crawler documents into the API view and do not download or process the PDFs again. The regulation API's derived views and API job metadata are currently in memory; the crawler's canonical documents and versions are in PostgreSQL.

Compliance checks may run synchronously or via `?async=true`; the generic job endpoint reports their status. Checks are stored and hashed as canonical JSON. Applicable-obligation checks use the existing Applicability Agent decision engine with the dimensions in the request, and the existing Verifier Agent checks citations. If verification fails, or relevant extracted obligations still need confirmation, the result is `PENDING_REVIEW`; the API does not present unverified impacts as facts. Invalid request bodies return HTTP 422 with a `VALIDATION_ERROR` response. No result claims that the platform has an official RBI integration or endorsement.

## Endpoints

The routes below are registered in the main FastAPI app (`app.main`). In the local development setup, tenant context comes from the `X-Tenant-ID` header; production authentication should supply the tenant context.

### Regulation ingestion and lookup

| Method and path | Purpose |
|---|---|
| `POST /v1/regulations/ingestions` | Queue a crawl of the configured RBI sources. Send no body; the existing crawler finds the PDFs. Returns a job ID and status URL. Supports `Idempotency-Key`. |
| `GET /v1/regulations/ingestions/{job_id}` | Check whether the crawler is queued, running, succeeded, or failed; on success, returns the crawler summary. |
| `GET /v1/regulations` | List regulations with pagination. Filters: `type`, `status`, `date`, `topic`, `nbfc_layer`. |
| `GET /v1/regulations/{regulation_id}` | Get regulation details and known versions. |
| `GET /v1/regulations/{regulation_id}/clauses` | Get extracted clauses and obligation candidates. |
| `GET /v1/jobs/{job_id}` | Get status for an ingestion job or an asynchronous compliance-check job. |

### Compliance checks

| Method and path | Purpose |
|---|---|
| `POST /v1/compliance/check` | Run a compliance assessment immediately. Send product, journey, vendor, data elements, customer type, and NBFC layer. Returns the result and a `check_id`. |
| `POST /v1/compliance/check?async=true` | Queue the same assessment and return HTTP 202 with a `job_id`; use `GET /v1/jobs/{job_id}` to track it. |
| `GET /v1/compliance/checks/{check_id}` | Retrieve one check's full result. |
| `GET /v1/compliance/checks` | List checks with pagination. Filters: `status`, `product`, `journey`, `vendor`, `date_from`, `date_to`, `human_review_required`. |
| `GET /v1/compliance/checks/{check_id}/verification` | Retrieve only the check's verification details, such as verdict, citations, failed checks, and human-review status. |

Example request body for `POST /v1/compliance/check`:

```json
{
  "product": "personal_loan_dla",
  "journey": "onboarding",
  "vendor": "lsp_abc",
  "data_elements": ["aadhaar", "pan"],
  "customer_type": "retail",
  "nbfc_layer": "middle_layer"
}
```

The check result is an assessment based on information available to the project. It is not an official RBI decision. A result that requires human review can be a normal outcome.

### Documents, search, and ingestion operations

| Method and path | Purpose |
|---|---|
| `GET /health` | Confirm the API is responding. |
| `POST /crawl` | Legacy/manual route that queues the same RBI crawl task as `POST /v1/regulations/ingestions`. |
| `GET /documents` | List stored documents and their latest version details. Optional `limit` (default 50, maximum 200). |
| `GET /documents/{document_id}/versions` | List stored versions of one document. |
| `GET /documents/{document_id}/versions/{version_id}/quality` | Show page-level text/OCR quality signals for a version. |
| `GET /quality-review` | List pages flagged for possible extraction review. Optional `limit` (default 50, maximum 200). |
| `GET /search?q={query}` | Search extracted document text. `q` must be at least two characters; optional `limit` (default 10, maximum 50). |
| `GET /failures` | List unresolved ingestion failures. Optional `limit` (default 50, maximum 200). |
| `POST /failures/{failure_id}/retry` | Queue a retry for an unresolved ingestion failure; returns HTTP 202. |
| `POST /failures/{failure_id}/resolve` | Mark an ingestion failure as resolved. |

### Regulatory document comparison

| Method and path | Purpose |
|---|---|
| `POST /diff/compare` | Compare a base document version with a newer version. Required query parameters: `base_version_id`, `new_version_id`. Optional page-range parameters let you limit the comparison. |
| `GET /diff/jobs` | List recent document-comparison jobs. Optional `limit` (default 20, maximum 100). |
| `GET /diff/jobs/{job_id}` | Retrieve a comparison job and its detected changes. |

### Verification

| Method and path | Purpose |
|---|---|
| `POST /v1/verify` | Run the verifier on submitted content and citations. |
| `POST /v1/verify/citations` | Check a list of citations against the corpus. |
| `POST /v1/verify/claims` | Check whether submitted claims are supported by the supplied source text and citations. |
| `GET /v1/verifications/{verification_id}` | Retrieve a saved verification by ID. |

### Remediation and human review

| Method and path | Purpose |
|---|---|
| `GET /v1/compliance/remediate/health` | Check that the remediation service is responding. |
| `POST /v1/compliance/remediate` | Generate a remediation plan for a submitted compliance gap. |
| `GET /v1/compliance/remediate/{plan_id}` | Retrieve a remediation plan. |
| `POST /v1/compliance/remediate/{plan_id}/approve` | Record a human reviewer decision and comments. |
| `GET /v1/compliance/remediate/{plan_id}/dossier` | View the plan's HTML review dossier. |

### Orchestration and end-to-end pipeline

| Method and path | Purpose |
|---|---|
| `POST /v1/orchestration/regulatory` | Start a regulatory workflow. |
| `POST /v1/orchestration/assessments` | Start an assessment workflow. |
| `GET /v1/orchestration/runs/{workflow_id}` | Check a workflow's current status. |
| `GET /v1/orchestration/runs/{workflow_id}/history` | View workflow history. |
| `POST /v1/orchestration/runs/{workflow_id}/resume` | Resume a workflow with a reviewer decision. |
| `POST /pipeline/trigger?document_id={id}&version_id={id}` | Queue the end-to-end compliance pipeline for a stored document version; returns HTTP 202. |
| `GET /pipeline/runs` | List recent end-to-end pipeline runs. Optional `limit` (default 20, maximum 100). |

The Applicability Agent also has a separate standalone service and its routes are not registered in this main FastAPI app. The automatic ingestion pipeline calls that service; the on-demand compliance check reuses its decision engine directly against stored obligation candidates.

Successful cross-tenant isolation failures return 404. API errors use `{"error":{"code":"NOT_FOUND","message":"Resource not found","request_id":"req_..."}}`.

## PowerShell examples

```powershell
$base = 'http://localhost:8000'
$headers = @{ 'X-Tenant-ID' = 'tenant-a' }

# Queue the configured RBI crawl (no PDF or URL is sent)
$ingestion = Invoke-RestMethod -Method Post -Uri "$base/v1/regulations/ingestions" `
  -Headers ($headers + @{ 'Idempotency-Key' = 'crawl-123' })

# Check the crawl status and final summary
Invoke-RestMethod -Method Get -Uri "$base$($ingestion.status_url)" -Headers $headers

# Regulation listing and filters
Invoke-RestMethod -Method Get -Uri "$base/v1/regulations?page=1&page_size=20&type=circular&status=active" -Headers $headers

# Regulation metadata
$regulationId = 'rbi:123-v1'
Invoke-RestMethod -Method Get -Uri "$base/v1/regulations/$regulationId" -Headers $headers

# Clauses and obligation candidates
Invoke-RestMethod -Method Get -Uri "$base/v1/regulations/$regulationId/clauses" -Headers $headers

# Synchronous compliance check
$checkBody = @{ product='personal_loan_dla'; journey='onboarding'; vendor='lsp_abc';
  data_elements=@('aadhaar','pan'); customer_type='retail'; nbfc_layer='middle_layer' } |
  ConvertTo-Json -Depth 8
$check = Invoke-RestMethod -Method Post -Uri "$base/v1/compliance/check" `
  -Headers $headers -ContentType 'application/json' -Body $checkBody

# Asynchronous compliance check
$asyncJob = Invoke-RestMethod -Method Post -Uri "$base/v1/compliance/check?async=true" `
  -Headers $headers -ContentType 'application/json' -Body $checkBody

# Retrieve a check
Invoke-RestMethod -Method Get -Uri "$base/v1/compliance/checks/$($check.check_id)" -Headers $headers

# List checks with filters
Invoke-RestMethod -Method Get -Uri "$base/v1/compliance/checks?product=personal_loan_dla&page=1&page_size=20" -Headers $headers

# Retrieve verification details
Invoke-RestMethod -Method Get -Uri "$base/v1/compliance/checks/$($check.check_id)/verification" -Headers $headers

# Retrieve either kind of job
Invoke-RestMethod -Method Get -Uri "$base/v1/jobs/$($asyncJob.job_id)" -Headers $headers
```

## Run the server and tests

From Windows PowerShell, with the project requirements installed:

```powershell
python -m uvicorn app.main:app --reload
python -m pytest -v
```

Swagger UI: `http://localhost:8000/docs`.

Focused tests for the regulation API and on-demand check are:

```powershell
python -m pytest tests/test_regulatory_api.py tests/test_regulatory_models.py tests/test_compliance_pipeline.py -q
```

## Limitations

- The crawler handles RBI-discovered PDFs, not DOCX or TXT. The new regulation ingestion trigger runs that crawler and does not take a caller-supplied document.
- Tests inject deterministic crawler/job behavior; no outbound RBI fetch is needed in unit tests.
- Existing content hashes cover original PDF bytes, not normalized text. Deduplication is scoped to the existing source URL.
- API regulation metadata, extracted obligation candidates, audit events, check results, and jobs use in-memory repositories. They do not survive restarts or coordinate across multiple API workers.
- Obligation extraction is a keyword-based candidate pass over exact source sentences, not a validated legal obligation extractor. Candidates are marked as requiring review; no obligation text is invented when source matching fails.
- Extracted obligations start with unconfirmed applicability scope. The initial API has no human-review endpoint to confirm scope, so these candidates alone do not produce a final applicable-obligation assessment.
- The API cannot establish source spans for chunks with ambiguous or incorrect legacy offsets and omits them.
- There is no tenant profile database or full relationship graph in this repository. Assessment applicability uses the request's declared product/journey/customer/layer and tenant graph lookups for verifier entities.
- The API does not yet connect an evidence vault. Caller-provided flags are not treated as proof, so the current local implementation does not mark obligations compliant based on those flags.
- Without a configured verifier LLM key, the compliance-check route skips model-based claim checks and marks the outcome for human review; deterministic citation checks still run.
- Asynchronous compliance-check jobs run in-process and can be lost on restart. Crawler ingestion jobs use Celery/Redis. Production deployment needs durable API results, audit events, and idempotency records.
- API version/supersession mappings are initially in memory. Existing PostgreSQL document versions remain stored, but API metadata must be moved to a durable repository for production.
- The existing legacy `/v1/verify` router still uses its existing corpus adapter; the new compliance check path uses `AppCorpusRepo` and tenant-scoped API registrations.
