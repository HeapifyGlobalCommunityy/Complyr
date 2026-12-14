# Complyr — The Compliance Operating System for Indian NBFCs

Complyr is an AI-native, API-first **Regulatory Change to Control** platform for Indian Non-Banking Financial Companies (NBFCs). It continuously ingests Reserve Bank of India (RBI) circulars, Master Directions, and notifications, detects semantic changes in regulatory obligations, determines NBFC-specific applicability and operational impact, verifies every claim against cited source spans ("grounded or silent"), and produces executable, human-approved remediation plans and hash-logged audit evidence.

All six cohort PRs (#1–#6) and **Core Integration & Wiring** are on `main`. This README documents **how much is done** and **what is left to be done** against the *Complyr v1.0 Product Specification (November 2026)*.

---

## Overall Progress Snapshot

| Area (Spec Reference) | Status | Notes |
|---|---|---|
| **Multi-Agent Core** (§5.1: Ingestion, Semantic Diff, Applicability, Impact, Verifier, Remediation, Human Review, Audit) | **Core Complete** | All agents implemented and unified under `app/main.py` (+ `Applicability-Agent` sidecar); `AuditAgent` currently produces workflow evidence manifests rather than full regulator-ready export packs |
| **Core Integration & Wiring** | **Done** | Unified FastAPI entrypoint, Alembic PostgreSQL migrations, tenant-bound API-key auth & scopes, Postgres/Nemotron adapters, sidecar Docker Compose, and E2E Celery pipeline |
| **Two-Tier Orchestration** (`orchestration/`) | **Done** | LangGraph regulatory + assessment workflows with bounded Jev decision gates, bearer/tenant checks, and SHA-256 audit manifests |
| **Canonical Obligation Graph & Compliance Fabric** (§3.1, §5 L3–L4) | **Not Started** | No unified graph (`Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline`) or living customer compliance state |
| **Privacy RAG (PRAG) & Dual-Rail Reasoning** (§3.1, WS3) | **Not Started** | Tenant API-key isolation & entity scope exist, but PII redaction, policy-based access control, and purpose-bound retrieval are not built |
| **One-API-Key Surface, SDK & Console** (§5 L1, §6) | **Partial** | Tenant-bound API-key auth & named route scopes are live; `watch()`/`check()`/`explain()`/`map()`/`remediate()`/`evidence()`/`kyc()`/`vendor()` SDK, unified Console, human login, Slack/Teams & mobile approvals remain |
| **KYC / V-CIP / AML Wedge** (§7) | **Not Started** | Only represented as demo scenarios in `team3_remediation`; dedicated `complyr.kyc()` engine not built |
| **Six Strategic Enterprise Additions** (§8.1–8.6) | **Not Started** | Atlas Intake, Market Standard, Assurance Portal, Sovereign BYOC, Native Lending Connectors, and 90-Day Shadow Run remain |
| **Expanded Sources & Production Hardening** (§3.1, §11.1, §12) | **Not Started** | Non-RBI sources (PMLA, DPDP, FATF, MCA, SEBI), S3 storage, quality telemetry, and CI/CD remain |

---

## What Is Done (Detailed)

### 1. Unified API, Alembic Migrations & Multi-Tenancy (`app/main.py`, `app/db.py`, `alembic/`)
- **Single FastAPI entrypoint (`app/main.py`):** Mounts Semantic Diff (`/diff/*`), Verifier (`/v1/verify*`, `/v1/verifications/*`), Remediation (`/v1/compliance/remediate*`), Orchestration (`/v1/orchestration/*`), Ingestion (`/crawl`, `/documents*`, `/search`, `/failures*`, `/quality-review`), and Pipeline (`/pipeline/trigger`, `/pipeline/runs`).
- **Authentication middleware:** Validates bearer API keys, enforces route scopes, and sets the authenticated tenant on `request.state.tenant_id`.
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
- **`orchestration/` (PR #6):** LangGraph-backed two-tier workflows (`/v1/orchestration/regulatory`, `/v1/orchestration/assessments`, run status/history/resume endpoints) with authenticated tenant boundary checks, bounded Jev decision gates (`decision_gate.py`), and `AuditAgent` (`audit_agent.py`) producing SHA-256 evidence manifests (`tests/test_orchestration.py`).
- **`app/pipeline.py`:** Automatically enqueues `run_compliance_pipeline_task` when `process_pdf_content()` ingests a new version (`AUTO_PIPELINE_ENABLED=true`), chaining **Ingestion → Semantic Diff → Applicability & Impact (sidecar) → Verifier → Remediation & Human Review** and logging execution traces in `pipeline_runs`.

---

## What Is Left To Be Done (Detailed Roadmap)

### A. Core Platform Capabilities (§3, §5, §6, §7)
1. **Canonical Obligation Graph & Compliance Fabric:** Build the structured graph schema (`Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline`) and the customer's living compliance fabric (policies, customer journeys, vendors, consent logs, data flows, tickets, approvals).
2. **Privacy RAG (PRAG) & Dual-Rail Reasoning:** Implement PII redaction, policy-based access control, and purpose-bound retrieval separating customer data from regulatory corpus reasoning, plus the dual-rail reasoning pipeline (Rail 1: authoritative regulatory text + internal evidence; Rail 2: reasoning + impact analysis).
3. **One-API-Key Experience Layer & SDK:** Build the unified `/v1/` SDK (`complyr.watch()`, `check()`, `explain()`, `map()`, `remediate()`, `evidence()`, `kyc()`, `vendor()`), unified customer Console, Slack/Teams integrations, and mobile reviewer approvals. Tenant-bound API keys and route scopes are implemented; human login and user roles remain future work.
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
- **Unified API (Ingestion, Diff, Verifier, Remediation, Orchestration, Pipeline):** `http://localhost:8000/docs` (when `COMPLYR_ENV=development`; in production set `COMPLYR_ENV=production` to disable `/docs`, `/redoc`, and `/openapi.json` for both the main API and standalone Remediation API). `/health` remains public for container and load-balancer probes; the remediation-specific `/v1/compliance/remediate/health` requires a key with `remediation:read`.
- **Applicability Sidecar UI & API:** `http://localhost:8001`
- The scheduled crawler continues to run via Celery Beat. Manual crawl and write operations require the matching `:write` scope.
- **API keys and scopes:** application routes (except `/health`, and development-only API schema pages) require `Authorization: Bearer <api-key>`. Keys are tenant-bound. New keys default to all read scopes and no write scopes. Create or revoke keys from the API container with `python -m app.auth_cli`; the secret is printed only at creation. For example:
  ```powershell
  docker compose exec api python -m app.auth_cli create-key --tenant-id acme-finance --tenant-name "Acme Finance" --key-name integration
  # A narrowly scoped key that can read documents and run semantic comparisons:
  docker compose exec api python -m app.auth_cli create-key --tenant-id acme-finance --tenant-name "Acme Finance" --key-name diff-integration --scope documents:read --scope diff:read --scope diff:write
  docker compose exec api python -m app.auth_cli list-keys --tenant-id acme-finance
  docker compose exec api python -m app.auth_cli list-tenants
  docker compose exec api python -m app.auth_cli revoke-key --key-id <key-id>
  # Suspend/reactivate an NBFC tenant without destroying its keys:
  docker compose exec api python -m app.auth_cli deactivate-tenant --tenant-id acme-finance
  docker compose exec api python -m app.auth_cli activate-tenant --tenant-id acme-finance
  # Create a same-tenant replacement with the same scopes; verify it before revoking the old key:
  docker compose exec api python -m app.auth_cli rotate-key --key-id <key-id> --key-name integration-2027 --expires-in-days 90
  ```
  Repeat `--scope` to grant specific access; omitting it keeps the key read-only. Available scopes are `documents:read/write`, `ingestion:read/write`, `pipeline:read/write`, `diff:read/write`, `verification:read/write`, `remediation:read/write`, `orchestration:read/write`, and `applicability:read/write`. Send the returned secret as `Authorization: Bearer <api-key>`. `X-Tenant-ID` is ignored. Human login and user roles are not part of this initial slice.
  `list-keys` shows each key's state (`active`, `expired`, or `revoked`), creation/expiration time, last successful use, and revocation time. Successful authenticated requests update `last_used_at`; rejected requests do not. Revocation is timestamped and repeated revocation leaves the original timestamp intact.
  `rotate-key` preserves the tenant, scopes, and Applicability profile mapping while leaving the old key active. The replacement secret is displayed once. Verify it with the client, then run `revoke-key --key-id <old-key-id>` to finish the rotation; if verification fails, the old key remains usable.
  Tenant deactivation immediately causes authentication to reject all its keys, without revoking them. Reactivation restores keys that are not individually expired or revoked. These operator commands are idempotent.

#### Production API key handling

- **Who creates keys:** a designated Complyr platform operator provisions tenant-bound integration keys after the NBFC is onboarded and its tenant/profile mapping is confirmed. The NBFC's named technical contact receives the secret through an approved secure channel. Human user accounts and roles are a separate future feature; do not use shared API keys as a substitute for individual human identities.
- **Who holds keys:** the NBFC's integration service should use the credential. Store it in that service's deployment secret manager (for example, a cloud secret manager or an orchestrator secret store) and grant access only to the runtime identity that needs it. Keep a separate operator-controlled recovery record for the key ID and owning integration, never for the raw secret.
- **Provisioning:** use `create-key` with only the required `--scope` values and an explicit `--expires-in-days` suitable for the integration's renewal process. The current CLI prints the secret once in its terminal output; run it only in a restricted operator environment, avoid session recording or copied terminal logs, and transfer the value directly into the approved secret manager. Do not put raw keys in source code, `.env` files committed to a repository, tickets, chat, shell history, screenshots, or monitoring logs.
- **Rotation:** create a replacement using `rotate-key`, store and deploy it to the integration, verify successful requests, then revoke the old key. The old key remains usable until the explicit revoke step, so keep the overlap brief and track completion.
- **Response and review:** use `revoke-key` immediately for suspected exposure; use `deactivate-tenant` for a broader tenant suspension. Review `list-keys` for expiry and last-use details, remove credentials from the secret manager when retired, and keep provisioning/revocation activity in the organization's operator audit process. Never log the Authorization header or raw API key.
- **Transport:** send keys only over HTTPS in production. Keep test and production credentials separate and use separate tenant/key names to make ownership clear.
- **Applicability API (port 8001):** it validates the same bearer key through the unified API and scopes profiles and assessments using an explicit tenant-to-profile mapping. The profile ID may differ from the tenant ID; a missing or invalid mapping receives `403`. The mapping is stored as `applicability_company_id` on the tenant. Existing tenants are backfilled to their previous same-ID profile mapping. Regulations are shared reference data. The service uses `COMPLYR_AUTH_URL` (Docker Compose sets it to `http://api:8000/internal/auth/me`). For a local `python run.py` process, set it to `http://localhost:8000/internal/auth/me`. Example demo key:
  ```powershell
  docker compose exec api python -m app.auth_cli create-key --tenant-id novafin-tenant --tenant-name "NovaFin Digital Credit Ltd (Demo)" --applicability-company-id nbfc-demo-01 --key-name applicability-demo
  # For an existing tenant, set or correct its profile mapping explicitly:
  docker compose exec api python -m app.auth_cli link-applicability-profile --tenant-id novafin-tenant --company-id nbfc-demo-01
  $apiKey = "<paste the returned key>"
  Invoke-RestMethod http://localhost:8001/api/companies -Headers @{ Authorization = "Bearer $apiKey" }
  ```
  The default key can read the linked profile and assessments. Add `--scope applicability:write` when creating a key to allow profile changes, regulation ingestion, assessment creation, or review submissions.
- **Tenant data boundaries:** NBFC profiles, applicability assessments, pipeline runs, verification records, remediation plans, and assessment workflow runs are isolated by the authenticated tenant. The RBI document corpus, search results, semantic-diff jobs, and regulatory framework library are shared reference data; ingestion failures and quality-review results are system-wide operational data. Running the Remediation API standalone still requires the same tenant API key and matching `remediation:read` or `remediation:write` scope.
- **Manual PDF import (if RBI returns a verification page):**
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

Endpoints read tenant identity only from `request.state.tenant_id`; request bodies and query parameters cannot select a tenant. The API-key middleware sets this state from the authenticated key. `X-Tenant-ID` headers are ignored.

Source spans use one-based PDF page numbers and zero-based, half-open Python character offsets into the normalized full text. Pages are joined with two newline characters. A chunk or obligation is exposed only when its text can be matched exactly to that normalized text; ambiguous or invalid legacy offsets are omitted. The existing PDF chunker can emit imperfect offsets around trimmed chunk boundaries, so those records may be omitted.

## Versioning, jobs, and verification

The RBI crawler discovers documents from the configured RBI sources, downloads and extracts PDFs, and stores document versions in PostgreSQL. When `AUTO_PIPELINE_ENABLED` is on, each newly stored version queues the existing downstream pipeline: semantic diff (when a prior version exists), the Applicability Agent sidecar, verifier, then remediation and human review when a change or impact is found. The daily Celery Beat schedule runs at 2:00 AM IST. The ingestion API starts this same crawler; it does not accept a separate PDF or URL.

`POST /v1/regulations/ingestions` returns a Celery task ID. Its status endpoint reports the queue state and the crawler's final summary; per-stage percentages are not currently reported. Regulation lookup endpoints map already stored crawler documents into the API view and do not download or process the PDFs again. The regulation API's derived views and API job metadata are currently in memory; the crawler's canonical documents and versions are in PostgreSQL.

Compliance checks may run synchronously or via `?async=true`; the generic job endpoint reports their status. Checks are stored and hashed as canonical JSON. Applicable-obligation checks use the existing Applicability Agent decision engine with the dimensions in the request, and the existing Verifier Agent checks citations. If verification fails, or relevant extracted obligations still need confirmation, the result is `PENDING_REVIEW`; the API does not present unverified impacts as facts. Invalid request bodies return HTTP 422 with a `VALIDATION_ERROR` response. No result claims that the platform has an official RBI integration or endorsement.

## Endpoints

The routes below are registered in the main FastAPI app (`app.main`). Send a valid bearer API key with the required route scope; the key determines the tenant.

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
$apiKey = '<paste-the-key-created-with-app.auth_cli>'
$headers = @{ Authorization = "Bearer $apiKey" }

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
- **Unit tests (host Python):**
  ```powershell
  pytest verifier_agent/tests/test_verifier.py team3_remediation/test_remediation.py tests/test_orchestration.py -v
  ```

### 2. Standalone Agent Services & Tests
```powershell
# Applicability Agent UI (standalone SQLite)
cd Applicability-Agent && pip install -r requirements.txt && python run.py

# Verifier Agent API & tests
cd verifier_agent && uvicorn main:app --reload --port 8001
pytest verifier_agent/tests/test_verifier.py -v

# Remediation Agent API & tests
# Run the standalone API on the same Compose network as Postgres and API keys
docker compose run --rm -p 8002:8002 api uvicorn team3_remediation.api:app --host 0.0.0.0 --port 8002
pytest team3_remediation/test_remediation.py -v

# Semantic Diff unit tests
pytest app/semantic_diff/test_engine.py -v
```

### Authentication and Tenant Isolation Tests

Run these from the repository root:

```powershell
python -m pytest tests/test_auth.py tests/test_authorization.py tests/test_auth_middleware.py Applicability-Agent/tests/test_repository_tenant_scope.py -v
```

---

## Stack

- **API & Web:** FastAPI 0.115, Uvicorn, Jinja2
- **Async & Scheduling:** Celery 5.5 + Redis
- **Databases:** PostgreSQL (SQLAlchemy 2.0 + `TSVECTOR` FTS), SQLite (Applicability UI)
- **PDF & OCR:** PyMuPDF (`fitz`) + Tesseract OCR + Pillow
- **LLM:** NVIDIA Nemotron-70B (`openai` SDK)
- **Containers:** Docker & Docker Compose
