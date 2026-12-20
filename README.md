# Complyr — The Compliance Operating System for Indian NBFCs

## Atlas intake and durable workflow update (20 December 2026)

- Atlas now supports document intake, background parsing, visible confidence flags, human mapping review, tenant-scoped graph updates and verifiable intake evidence packs.
- Compliance jobs and LangGraph workflow/checkpoint/outbox state use PostgreSQL, with Celery processing and recovery. SQLite remains an explicit single-instance development option.
- Fixed unified API startup and Docker worker imports. Migrations now extend through `0011_atlas_intake`; normal API startup applies them.
- Validation: 465 tests passed, 3 skipped; separate real API/Redis/Celery/PostgreSQL Atlas acceptance passed. This uses synthetic intake data, not a live regulatory end-to-end certification. Browser visual validation is still pending.
- Still required: approved semantic/vision extraction, external connectors and verified reviewer identity/RBAC. Intake approval is not regulatory verification or remediation closure.

Reproduce the isolated acceptance test (requires Docker and project test dependencies):

```sh
docker build -t complyr-atlas-complete-validation:local .
python tests/atlas_docker_acceptance.py
```

The harness uses a disposable loopback-only deployment and removes only its labeled test resources. Existing Compose services are not replaced.

Complyr is an AI-native, API-first **Regulatory Change to Control** platform for Indian Non-Banking Financial Companies (NBFCs). It continuously ingests Reserve Bank of India (RBI) circulars, Master Directions, and notifications (plus opt-in PMLA/FIU-IND, DPDP/MeitY, FATF, MCA, and SEBI feeds), detects semantic changes in regulatory obligations, determines NBFC-specific applicability and operational impact, verifies every claim against cited source spans ("grounded or silent"), maps obligations across a living compliance fabric, protects customer data via Privacy RAG (PRAG), and produces executable, human-approved remediation plans backed by a tamper-evident Audit Evidence Vault and one-click PDF/ZIP export bundles.

All cohort PRs (#1–#12) are merged into `main`. The **Canonical Obligation Graph & Compliance Fabric**, **Privacy RAG (PRAG) & Dual-Rail Reasoning**, **Security Hardening & DevSecOps CI**, and **Phases 1–7 of the platform roadmap** (Persistent Regulation API & Exports, Presidio NER Redaction, Expanded Corpus, OIDC/MFA & Slack/Teams Alerts, KYC/V-CIP/AML, Continuous Vendor Risk, and Unified Python/JS SDK + Responsive Console UI) are implemented and verified locally.

---

## Overall Progress Snapshot

| Area (Spec Reference) | Status | Notes |
|---|---|---|
| **Multi-Agent Core** (§5.1: Ingestion, Semantic Diff, Applicability, Impact, Verifier, Remediation, Human Review, Audit) | **Done (Core)** | All 8 agents implemented and unified under `app/main.py` (+ `Applicability-Agent` sidecar) |
| **Core Integration & Wiring** | **Done** | Unified FastAPI app, Alembic migrations (`0001`–`0008`), Postgres/Nemotron adapters, Docker Compose sidecar, and E2E Celery pipeline |
| **Tenant-Bound API Key Auth & Scopes** (PR #8) | **Done** | Bearer API keys, `:read`/`:write` route scopes (`documents`, `ingestion`, `pipeline`, `diff`, `verification`, `remediation`, `orchestration`, `applicability`, `graph`, `prag`, `exports`, `kyc`, `vendor`), rotation/suspension CLI (`app/auth_cli.py`), `X-Tenant-ID` ignored for auth |
| **Persistent Regulation & Compliance APIs** (PR #9, Phase 1) | **Done** | Migrated from `InMemory*Repo` to PostgreSQL (`regulatory/orm_models.py`, `regulatory/pg_repositories.py`, Alembic `0008`), structured error envelopes, `X-Request-ID`, and one-click PDF/ZIP export bundles (`app/exports/`) |
| **Audit Evidence Vault & Remediation Closure** (PR #10) | **Done** | Persistent SHA-256 hash-chained Audit Evidence Vault (`app/audit_vault.py`), evidence packs, action tracking, resolution evidence verification, and verified closure |
| **Two-Tier Orchestration & HITL Review Workflow** (PRs #6, #12) | **Done** | LangGraph regulatory + assessment workflows, bounded Jev gates, pending review queue (`/v1/orchestration/reviews/pending`), `PAUSED`/role validation, and `CHANGES_REQUESTED` loop |
| **Canonical Obligation Graph & Compliance Fabric** (§3.1, §5 L3–L4) | **Done** | `app/obligation_graph/`, Alembic `0007`, 8-hop chain traversal + gap reporting, canonical protection (`ingestion:write`), and living fabric CRUD/snapshot (`/v1/graph/*`, `/v1/fabric/*`) |
| **Privacy RAG (PRAG), Dual-Rail & NER Redaction** (§3.1, WS3, Phase 2) | **Done** | `app/prag/`, deterministic Indian PII regex redactor (HMAC-pseudonymized) + optional Presidio NER backend (`app/prag/ner.py`, `requirements-ner.txt`), deny-by-default PBAC, segregated retrieval, dual-rail signal separation, and Verifier gate (`/v1/prag/*`) |
| **Expanded Regulatory Corpus** (§3.1, Phase 3) | **Done** | `app/sources.py` registers 12 sources (RBI core enabled; RBI FAQs/drafts/press releases + PMLA/FIU-IND, DPDP/MeitY, FATF, MCA, SEBI opt-in), `validate_source_url()`, and `GET /v1/regulations/sources` |
| **Human Auth (OIDC/MFA), RBAC & Alerts** (§5 L1, Phase 4) | **Done** | `app/oidc_auth.py` (MFA claim checks, role-to-scope mapping) and `app/alerts.py` (SSRF-guarded Slack/Teams webhook dispatchers with PII redaction) |
| **KYC / V-CIP / AML Engine (`complyr.kyc()`)** (§7, Phase 5) | **Done** | `app/kyc/` — V-CIP control checks, periodic review scheduling, PMLA AML scenario library, sanctions screening, KYC drift detection, and case files (`/v1/kyc/*`) |
| **Continuous Vendor Risk (`complyr.vendor()`)** (§7, Phase 6) | **Done** | `app/vendor/` — deterministic risk scoring reusing `FabricVendor` & `FabricDataFlow`, expiry/localization/encryption checks, `report_sha256`, and alerts (`/v1/vendors*`) |
| **One-API-Key SDK, Unified Console & Mobile Approvals** (§5 L1, §6, Phase 7) | **Done** | Python SDK (`sdk/python/complyr/`) and zero-dependency JS/TS SDK (`sdk/js/src/index.ts`) exposing `watch`, `check`, `explain`, `map`, `remediate`, `evidence`, `kyc`, `vendor`; responsive HTML Console & mobile approvals at `GET /console` (`app/console/`) |
| **Security Hardening & DevSecOps CI** | **Done** | `app/security.py` (SSRF/DNS/redirect/size caps, security headers), `defusedxml`, PDF/OCR limits & timeouts, atomic write-once storage + SHA-256 read checks, Celery JSON-only + time limits, non-root `Dockerfile`, hardened `docker-compose.yml`, `.github/workflows/security.yml`, `.pre-commit-config.yaml` |
| **Six Strategic Enterprise Additions** (§8.1–8.6) | **Not Started** | Atlas Intake, Market Standard, Assurance Portal, Sovereign BYOC, Native Lending Connectors, and 90-Day Shadow Run remain |
| **Cloud Production Hardening** (§11.1, §12) | **Not Started** | Dependabot CVE upgrades, Redis-backed rate limiting, S3 Object Lock, Vault/Secrets Manager, live Postgres/Docker CI, and quality telemetry remain |

---

## What Is Done (Detailed)

### 1. Unified API, Auth, Security Middleware & Alembic (`app/main.py`, `app/auth_middleware.py`, `app/authorization.py`, `app/security.py`, `alembic/`)
- **Single FastAPI entrypoint (`app/main.py`):** Mounts Ingestion, Semantic Diff (`/diff/*`), Regulation & Compliance Check (`/v1/regulations/*`, `/v1/jobs/*`, `/v1/compliance/check*`), Verifier (`/v1/verify*`, `/v1/verifications/*`), Remediation & Audit (`/v1/compliance/remediate*`), Orchestration (`/v1/orchestration/*`), Obligation Graph (`/v1/graph/*`), Compliance Fabric (`/v1/fabric/*`), PRAG (`/v1/prag/*`), Exports (`/v1/exports*`), KYC/V-CIP/AML (`/v1/kyc/*`), Vendor Risk (`/v1/vendors*`), Pipeline (`/pipeline/*`), and Console (`/console`).
- **Tenant-bound API-key auth & scopes:** All API routes (except `/health`, the static `/console` shell, and dev-only docs when `COMPLYR_ENV=development`) require `Authorization: Bearer <api-key>` with matching `:read`/`:write` scopes across 13 domains (`documents`, `ingestion`, `pipeline`, `diff`, `verification`, `remediation`, `orchestration`, `applicability`, `graph`, `prag`, `exports`, `kyc`, `vendor`). Unclassified routes fail closed (`403`); `X-Tenant-ID` is ignored for auth.
- **Security headers & input limits:** `security_headers_middleware` sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `CSP`, and production `HSTS`. `GET /search?q=` enforces `max_length=256`.
- **Alembic migrations (`0001`–`0008`, single linear head):** Versioned schema covering ingestion, semantic diffs, tenant entities, verification records, remediation plans/decisions/actions/resolution evidence, audit vault events/packs, pipeline runs, obligation graph/fabric tables (`0007`), and persistent regulation/export tables (`0008`).

### 2. Hardened Regulatory Ingestion, Storage & Expanded Corpus (`app/crawler.py`, `app/sources.py`, `app/extract.py`, `app/storage.py`, `app/local_import.py`, `app/celery_app.py`)
- Crawls four RBI sources daily at 2:00 AM IST via Celery Beat or on-demand via `POST /crawl` / `POST /v1/regulations/ingestions`, with CAPTCHA/human-verification detection.
- **Expanded source registry (`app/sources.py`):** 12 registered sources — RBI core enabled; RBI FAQs, draft directions, press releases, PMLA/FIU-IND, DPDP/MeitY, FATF, MCA, and SEBI configured opt-in (`enabled=False`), with `classify_document_kind()` and `GET /v1/regulations/sources`.
- **SSRF & resource protection:** `validate_source_url()` / `validate_rbi_url()` enforce HTTPS, allowlisted domains, port `443`, no embedded credentials, and block non-public/link-local IPs. `safe_fetch()` validates every redirect hop and streams with `MAX_PDF_BYTES` (`25 MiB`). RSS parsing uses `defusedxml.ElementTree`.
- **PDF/OCR hardening:** Caps `MAX_PDF_PAGES` (`500`) and `MAX_PIXMAP_PIXELS` (`25M`), rejects encrypted PDFs, sets `Image.MAX_IMAGE_PIXELS`, and enforces Tesseract `timeout=30`.
- **Immutable storage:** `put_pdf()` uses atomic write-once temp-file + `os.replace` and refuses overwriting existing keys with different content; `read_pdf()` verifies `expected_sha256`.
- **Manual import & Celery safety:** `local_import.py` validates `source_url` and checks file size before reading. Celery enforces JSON-only serialization (`accept_content=["json"]`), soft/hard task time limits (`120s`/`180s`), and `task_reject_on_worker_lost=True`.

### 3. Persistent Regulation API, Semantic Diff, Applicability & Export Bundles (`regulatory/`, `app/semantic_diff/`, `Applicability-Agent/`, `compliance/`, `app/exports/`)
- **Persistent repositories:** `regulatory/orm_models.py` (8 tables) and `regulatory/pg_repositories.py` (`PostgresRegulationRepo`, `PostgresJobRepo`, `PostgresAuditRepo`, `PostgresProfileRepo`, `PostgresAssessmentRepo`) wired into `app/main.py`, replacing `InMemory*Repo`.
- **Semantic Diff & Applicability:** Clause-level legal change detection via **Nemotron-70B** with deterministic heuristic fallback (`7` change categories + modality shifts + exact character offsets), plus sidecar `Applicability-Agent` (`applicability:8001`) and on-demand `POST /v1/compliance/check`.
- **Export Bundles (`app/exports/`):** Generates one-click regulator/board ReportLab PDF + SHA-256 `manifest.json` + atomic write-once ZIP packs with PII redaction enabled by default (`/v1/exports*`).

### 4. Verifier, Remediation, Closure & Audit Evidence Vault (`verifier_agent/`, `team3_remediation/`, `app/audit_vault.py`)
- Verifier enforces **grounded or silent** checks (doc status, quote match, forbidden claims, k-anonymity `k>=10`, tenant scope, evidence hashes) with Postgres/Nemotron adapters (`ports.py`).
- Remediation generates policy redlines, control specs, Jira/ServiceNow tickets, QA cases, and vendor questionnaires with strict risk/confidence quorum routing, terminal states, PostgreSQL persistence, action tracking, resolution evidence verification, and verified closure.
- Persistent, tenant-scoped **Audit Evidence Vault** with SHA-256 hash-chain integrity and verifiable evidence packs.

### 5. Canonical Obligation Graph & Living Compliance Fabric (`app/obligation_graph/`)
- Full 8-hop chain schema (`OBLIGATION → APPLIES_TO → CONTROL → EVIDENCE → OWNER → SYSTEM → RISK → DEADLINE`) with BFS traversal, `missing_links`, and `chain_complete` reporting.
- Canonical (`__canonical__`) regulatory obligations require `ingestion:write` to mutate (preventing cross-tenant graph poisoning), while tenant nodes/edges/fabric items are strictly isolated.
- Living Fabric entities: policies, journeys, vendors, tokenized append-only consent logs (SHA-256), data flows (India region check), tickets, approvals (SHA-256), and `/v1/fabric/snapshot`.

### 6. Privacy RAG (PRAG), Dual-Rail Reasoning & NER Redaction (`app/prag/`)
- **Hybrid PII Redactor (`redactor.py`, `ner.py`):** Deterministic HMAC-pseudonymized masking of `EMAIL`, `PAN` (case-insensitive), `IFSC` (case-insensitive), `BANK_ACCOUNT`, `AADHAAR`, `PHONE` (plain/spaced/hyphenated), and `UPI` using `PRAG_REDACTION_SECRET` (CSPRNG fallback), paired with an optional lazy-loaded **Microsoft Presidio** NER backend (`requirements-ner.txt`, `PRAG_NER_ENABLED=false` by default) and `LEGAL_ALLOWLIST` filtering.
- **Deny-by-default PBAC (`policy.py`):** Explicit `(Purpose, DataZone)` matrix; `CUSTOMER_DATA` is always prohibited from LLM retrieval; exact scope enforcement per zone (no `prag:write` escalation bypass).
- **Segregated Retriever & Dual-Rail Pipeline (`retriever.py`, `dual_rail.py`):** Separates canonical regulatory corpus from redacted tenant zones, labels `REGULATORY_REQUIREMENT` / `TENANT_FACT` / `AI_RECOMMENDATION`, gates every output through `VerifierAgent`, and stamps `audit_sha256`.

### 7. Human Auth (OIDC/MFA), Alerts, KYC/V-CIP/AML, Vendor Risk, SDKs & Console
- **OIDC/MFA & Alerts (`app/oidc_auth.py`, `app/alerts.py`):** Role-to-scope mapping, MFA claim verification (`amr`/`acr`), and SSRF-guarded Slack/Teams Adaptive Card webhook dispatchers with PII redaction.
- **KYC / V-CIP / AML (`app/kyc/`):** V-CIP control checks, risk-based periodic review scheduling, PMLA AML scenario library, sanctions screening, KYC drift detection, and case files (`/v1/kyc/*`). Statutory thresholds are marked for compliance-counsel verification.
- **Continuous Vendor Risk (`app/vendor/`):** Deterministic factor-attributed risk scorer over `FabricVendor` and `FabricDataFlow` (tier, India localization, attestation validity/expiry, non-India/unencrypted flows), `report_sha256` digest, `human_review_required` flag, and `/v1/vendors`, `/v1/vendors/alerts`, `/v1/vendors/{vendor_id}/risk`.
- **Unified SDKs (`sdk/python/`, `sdk/js/`):** Single-API-key Python (`httpx`) and zero-dependency JS/TS (`fetch`) SDKs exposing `watch`, `check`, `explain`, `map`, `remediate`, `evidence`, `kyc`, and `vendor`.
- **Responsive Console & Mobile Approvals (`app/console/`):** Self-contained HTML shell at `GET /console` (`Cache-Control: no-store`, zero external CDNs, `textContent`-only rendering, API key in `sessionStorage` only) with **Radar**, **Approvals** (mobile-first one-tap confirmation), **Exports**, **KYC / AML**, and **Vendors** tabs.

### 8. Container Hardening & DevSecOps CI (`Dockerfile`, `docker-compose.yml`, `.github/workflows/security.yml`, `.pre-commit-config.yaml`)
- Non-root `complyr` user (`10001:10001`), pinned `python:3.12-slim-bookworm`, `HEALTHCHECK`, no `--reload`.
- Compose binds ports to `127.0.0.1`, requires `POSTGRES_PASSWORD` & `REDIS_PASSWORD`, disables dangerous Redis commands, separates `internal_net` + `egress_net`, and applies `read_only`, `tmpfs`, `cap_drop: [ALL]`, `no-new-privileges`, `pids_limit`, `mem_limit`, and `cpus`.
- GitHub Actions workflow running Bandit, Semgrep, `pip-audit`, Gitleaks, Hadolint, Trivy (fail on `HIGH`/`CRITICAL`), ZAP baseline, and SARIF upload; `.pre-commit-config.yaml` for local checks.

---

## What Is Left To Be Done

### A. Six Strategic Enterprise Additions (§8.1–8.6)
1. **Complyr Atlas Intake Layer:** Document-to-graph ETL (Excel, SharePoint, PDF contracts, SOPs, LOS/LMS exports, screenshots) with confidence scoring and batch human validation.
2. **Complyr Market Standard:** Opt-in, anonymized cohort benchmarking with strict k-anonymity (`>= 10–15` NBFCs).
3. **Complyr Assurance Portal:** Read-only, time-bound, least-privilege portal for auditors, counsel, board committees, and inspectors.
4. **Sovereign Deployment (BYOC & Private Models):** Complyr Cloud, India VPC, BYOC/on-prem, and Hybrid tiers with localized open models (Llama 3, Gemma 2).
5. **Native Lending Connectors:** SharePoint/GDrive/S3/Azure Blob, Excel/CSV, FinnOne/Lentra/Salesforce FSC, Karza/Signzy/Perfios/IDfy, Jira/ServiceNow/Zendesk, Databricks/Snowflake/BigQuery.
6. **90-Day Shadow Run & Scorecard:** Silent background comparison mode producing CRO Shadow Scorecards.

### B. Cloud Production Hardening & Live Integration
7. **Dependency CVE upgrades & rate limiting:** Resolve Dependabot alerts (60 previously reported on `origin/main`: 5 critical, 37 high, 18 moderate), pin hashes (`pip-compile --generate-hashes`), and add Redis-backed `slowapi` rate limiting.
8. **Cloud storage, secrets & observability:** Migrate PDFs and export bundles to **S3 Object Lock (WORM)**, move secrets to AWS Secrets Manager / Vault, separate `complyr_migrator` vs `complyr_app` DB roles, and add Prometheus/Grafana alerting with 180-day CERT-In log retention in India.
9. **Live OIDC/IdP wiring & Presidio model packaging:** Wire `app/oidc_auth.py` to a live Keycloak/Auth0/Entra JWKS endpoint and build an optional container image target including `requirements-ner.txt` + spaCy model weights.
10. **Live Postgres/Docker integration CI:** Run the 5 tests requiring `celery`, `psycopg`, and `langgraph-checkpoint-sqlite` (`app/semantic_diff/test_engine.py`, `tests/test_hitl.py`, `tests/test_orchestration.py`, `tests/test_regulatory_api.py`, `tests/test_validation.py`) in Docker CI.

---

## Verified Test & Integration Status

Verified on host Python (`Python 3.13.3`):
- **Root host-compatible suite (all Phases 1–7, Auth, Audit Vault, Remediation, Verifier, Obligation Graph, PRAG, Security Hardening & Compliance Pipeline):** `300 passed, 1 skipped, 0 failed` (`17.69s`)
- **Applicability-Agent (`Applicability-Agent/tests/`):** `65 passed, 0 failed` (`4.95s`)
- **Total verified host tests:** **`365 passed, 1 skipped, 0 failed`**
- **Python syntax check (`py_compile`):** `75 files OK`
- **Alembic chain integrity:** Single linear chain `0001` → `0008_persistent_regulation_and_exports` (no branches or broken parents)
- **RBAC route-scope check (Phases 1–7 routers):** `38 mounted routes checked, 0 unclassified / invalid scopes`
- **Requires Docker dependencies** (`celery`, `psycopg`, `langgraph-checkpoint-sqlite`): `app/semantic_diff/test_engine.py`, `tests/test_hitl.py`, `tests/test_orchestration.py`, `tests/test_regulatory_api.py`, `tests/test_validation.py`.

---

## Running Locally

```powershell
Copy-Item .env.example .env
# Set strong POSTGRES_PASSWORD, REDIS_PASSWORD, PRAG_REDACTION_SECRET, and optional NVIDIA_API_KEY
docker compose up --build -d
```

- **Console & Mobile Approvals:** `http://127.0.0.1:8000/console`
- **Unified API Docs:** `http://127.0.0.1:8000/docs` (only when `COMPLYR_ENV=development`; disabled in production).
- **Applicability Sidecar:** `http://127.0.0.1:8001`
- **Python SDK (editable install):** `pip install -e sdk/python`
- **API key & tenant CLI:**
  ```powershell
  docker compose exec api python -m app.auth_cli create-key --tenant-id acme-finance --tenant-name "Acme Finance" --key-name integration
  docker compose exec api python -m app.auth_cli list-keys --tenant-id acme-finance
  docker compose exec api python -m app.auth_cli rotate-key --key-id <key-id> --key-name integration-2027 --expires-in-days 90
  docker compose exec api python -m app.auth_cli revoke-key --key-id <key-id>
  ```
- **Run host-compatible test suites:**
  ```powershell
  python -m pytest --ignore=app/semantic_diff/test_engine.py --ignore=tests/test_hitl.py --ignore=tests/test_orchestration.py --ignore=tests/test_regulatory_api.py --ignore=tests/test_validation.py -q
  python -m pytest Applicability-Agent/tests/ -q
  ```
