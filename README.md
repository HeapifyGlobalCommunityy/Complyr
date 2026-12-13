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
