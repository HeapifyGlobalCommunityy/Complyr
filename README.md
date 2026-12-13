# Complyr — The Compliance Operating System for Indian NBFCs

Complyr is an AI-native, API-first **Regulatory Change to Control** platform for Indian Non-Banking Financial Companies (NBFCs). It continuously ingests Reserve Bank of India (RBI) circulars, Master Directions, and notifications, detects semantic changes in regulatory obligations, determines NBFC-specific applicability and operational impact, verifies every claim against cited source spans ("grounded or silent"), and produces executable, human-approved remediation plans and immutable audit evidence.

All five initial cohort PRs (#1–#5) are merged into `main`. This README documents **what is built and working today** versus **what remains** against the *Complyr v1.0 Product Specification (November 2026)*.

---

## Status Summary

| Workstream / Component | Spec Reference | Current State | Integration Status |
|---|---|---|---|
| **1. Ingestion Agent** (`app/`) | §5.1.1, Workstream 1 | **Done** | Wired in `app/main.py` & `app/db.py` (Docker) |
| **2. Semantic Diff Agent** (`app/semantic_diff/`) | §5.1.2, Workstream 2 | **Done** | Wired in `app/main.py` (`/diff/*`) & `app/db.py` |
| **3. Applicability & Impact Agents** (`Applicability-Agent/`) | §5.1.3–4, Workstream 2 | **Done (v1)** | Standalone FastAPI + SQLite; uses unified API-key validation and tenant-scoped profiles |
| **4. Verifier Agent** (`verifier_agent/`) | §5.1.5, Workstream 3 | **Done (core)** | Standalone router + protocol ports (needs Postgres `CorpusRepo` / `TenantGraphRepo` adapters & mounting) |
| **5. Remediation & Human Review Agents** (`team3_remediation/`) | §5.1.6 & §5.1.8 | **Done (core)** | Standalone router + in-memory store (needs DB persistence & mounting into `app/main.py`) |
| **6. Audit Agent & Evidence Vault** | §5.1.7, Workstream 5 | **Partial** | SHA-256 plan/decision hashing exists in `team3_remediation/human_review.py`; full regulator-ready Evidence Vault & export packs not built |
| **7. Obligation Graph & Compliance Fabric** | §3.1, §5 Layer 3–4 | **Not Started** | No unified graph (`Obligation → Applies To → Control → Evidence → Owner → System → Risk → Deadline`) |
| **8. Privacy RAG (PRAG) & Dual-Rail Reasoning** | §3.1, Workstream 3 | **Not Started** | Tenant isolation, PII redaction, and purpose-bound retrieval not yet implemented |
| **9. One-API-Key Surface & Experience Layer** | §5 Layer 1, §6 | **Partial** | Tenant-bound API-key authentication and named route scopes are implemented; user console, human login, unified SDK and product endpoints remain |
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
   - Extend the tenant-bound, scoped API-key auth with human user management and the unified `/v1/` endpoints and Python/REST SDK: `complyr.watch()`, `complyr.check()`, `complyr.explain()`, `complyr.map()`, `complyr.remediate()`, `complyr.evidence()`, `complyr.kyc()`, and `complyr.vendor()`.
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
- Swagger UI: **http://localhost:8000/docs** when `COMPLYR_ENV=development` (the local `.env.example` enables it). In production, set `COMPLYR_ENV=production`; `/docs`, `/redoc`, and `/openapi.json` are disabled for both the main API and standalone Remediation API. `/health` remains public for container and load-balancer probes; the remediation-specific `/v1/compliance/remediate/health` requires a key with `remediation:read`.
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
- Manual PDF import (if RBI returns a verification page):
  ```powershell
  docker compose exec worker python -m app.local_import `
    --source-url "https://rbidocs.rbi.org.in/..." `
    --title "Document title" /incoming/filename.pdf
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
