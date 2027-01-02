# Complyr

**The Compliance Operating System for Indian NBFCs.**

Complyr is an AI-native, API-first **Regulatory Change to Control** platform for Indian Non-Banking Financial Companies (NBFCs). It continuously monitors Reserve Bank of India (RBI) circulars, Master Directions, and notifications (plus optional PMLA/FIU-IND, DPDP/MeitY, FATF, MCA, and SEBI feeds), detects semantic changes in obligations, maps what is impacted across products, journeys, vendors, policies, and controls, verifies every claim against exact source citations, and produces human-approved remediation plans backed by tamper-evident audit evidence.

> **Important:** Complyr enforces **zero unsupported conclusions released without citation and human review**. All AI-assisted outputs are advisory and subject to compliance-owner approval. External auditor access is provided through the **Assurance Portal** and implies no official affiliation with the Reserve Bank of India.

---

## Table of Contents

1. [Why Complyr](#1-why-complyr)
2. [Key Capabilities](#2-key-capabilities)
3. [Quick Start](#3-quick-start)
4. [SDK Usage (Python & JS/TS)](#4-sdk-usage-python--jsts)
5. [Console & Web UI](#5-console--web-ui)
6. [API Overview](#6-api-overview)
7. [Security, Privacy & Sovereign Deployment](#7-security-privacy--sovereign-deployment)
8. [Production Deployment & Operations](#8-production-deployment--operations)
9. [Running Tests](#9-running-tests)
10. [Repository Structure](#10-repository-structure)

---

## 1. Why Complyr

Most NBFC compliance workflows still rely on manual tracking across emails, spreadsheets, and PDFs. Complyr replaces that fragile chain by directly answering four questions whenever a regulation changes:

- **What changed?** Semantic obligation diffs (new rules, altered thresholds, revised deadlines, and modality shifts) instead of raw PDF text comparisons.
- **Who is impacted?** Applicability classified by NBFC layer, deposit-taking status, product type, digital lending usage, LSP dependence, and data flows.
- **What must be fixed?** Actionable remediation plans, policy drafts, ticket payloads, and human-in-the-loop approval workflows.
- **What proves it was fixed?** Hash-chained audit records and one-click PDF/ZIP evidence packs ready for internal audit, statutory audit, or regulatory inspection.

---

## 2. Key Capabilities

- **Continuous Regulatory Ingestion:** Daily monitoring of RBI RSS feeds and listing pages (Master Directions, notifications, NBFC updates), PDF text extraction with OCR fallback, SHA-256 versioning, and optional support for RBI FAQs, drafts, press releases, PMLA/FIU-IND, DPDP/MeitY, FATF, MCA, and SEBI sources.
- **Semantic Change Detection & Applicability:** Identifies clause-level regulatory shifts and evaluates NBFC-specific impact using a dedicated applicability service.
- **Canonical Obligation Graph & Compliance Fabric:** Tracks the full 8-hop chain (`OBLIGATION → APPLIES_TO → CONTROL → EVIDENCE → OWNER → SYSTEM → RISK → DEADLINE`) alongside live tenant state (policies, customer journeys, vendors, consent logs, data flows, tickets, and approvals).
- **Grounded Verification & Remediation:** Verifies claims against exact source spans before release, enforces maker-checker approvals with transactional `SELECT ... FOR UPDATE` decision persistence, tracks remediation actions, and seals verified evidence in a tamper-evident **Audit Evidence Vault**.
- **Privacy RAG (PRAG) & Dual-Rail Reasoning:** Combines deterministic Indian PII redaction (`PAN`, `AADHAAR` with Verhoeff checksum + dot/space/hyphen formats, `ACCOUNT_ID` fallback for sensitive 12-digit context, `IFSC`, `BANK_ACCOUNT` incl. `"account number is ..."`, context-scoped `DOB`, oddly grouped `PHONE`, `EMAIL`, `UPI`) with optional Microsoft Presidio NER, deny-by-default policy-based access control, required `PRAG_REDACTION_SECRET` (fail-closed startup), and strict separation between regulatory text, tenant facts, and AI recommendations.
- **Independent Multi-Model LLM Runtime (`app/llm_runtime.py`):** Uses distinct live defaults for generation (`nvidia/nemotron-3.5-lightning-30b-a3b`) and verification (`nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`), enforces `VERIFIER_MODEL != NEMOTRON_MODEL`, logs structured token/latency telemetry, caches only canonical regulatory inputs (`contains_tenant_data=False`), reuses clients with exponential backoff, and batches claim verification.
- **KYC / V-CIP / AML Intelligence:** V-CIP control checks, risk-based periodic review scheduling, PMLA-aligned AML scenarios, sanctions list normalization (`OpenSanctions`, `UN`, `OFAC`, `UAPA`), drift detection, and case files.
- **Continuous Vendor Risk:** Factor-attributed risk scoring for LSPs, digital lending apps, cloud providers, collections agencies, and KYC vendors (data localization, attestation validity/expiry, and encryption checks).
- **Atlas Brownfield Intake:** Ingests existing spreadsheets, SOPs, PDFs, and legacy records into draft graph mappings with confidence scores and mandatory human review.
- **Market Standard Benchmarking:** Opt-in, anonymized peer cohort metrics enforcing strict **k-anonymity (`k ≥ 10`)**, per-segment opt-outs, and templated peer clauses labeled clearly as market practice (never regulatory approval).
- **Assurance Portal:** Read-only, time-bound, revocable access grants for statutory auditors, legal counsel, board committees, and inspectors — including reproducible audit sampling and exception tracking.
- **90-Day Shadow Run:** Silent background comparison against manual compliance triage, producing a signed **CRO Shadow Scorecard** (recall, speedup factor, hours saved, and cutover readiness).
- **Native Lending Connectors:** Security-validated catalog of 18 connectors across storage (SharePoint, Google Drive, S3, Azure Blob), tabular intake (Excel/CSV), lending cores (FinnOne, Lentra, Salesforce FSC), KYC bureaus (Karza, Signzy, Perfios, IDfy), ticketing (Jira, ServiceNow, Zendesk), and data warehouses (Databricks, Snowflake, BigQuery).

---

## 3. Quick Start

### Prerequisites
- Docker and Docker Compose
- Optional: an NVIDIA API key for hosted Nemotron LLM inference (local deterministic fallbacks work without one)

### Start the Stack
```bash
cp .env.example .env
# Update POSTGRES_PASSWORD, REDIS_PASSWORD, PRAG_REDACTION_SECRET, and optional NVIDIA_API_KEY
docker compose up --build -d
```

### Create a Tenant API Key
```bash
docker compose exec api python -m app.auth_cli create-key \
  --tenant-id acme-finance \
  --tenant-name "Acme Finance" \
  --key-name quickstart
```

### Default Local Endpoints
| Service | URL |
|---|---|
| Unified REST API | `http://127.0.0.1:8000` |
| Built-in Web Console | `http://127.0.0.1:8000/console` |
| OpenAPI Docs *(dev mode only)* | `http://127.0.0.1:8000/docs` |
| Applicability Sidecar | `http://127.0.0.1:8001` |
| Prometheus Metrics *(when `METRICS_PUBLIC=true`)* | `http://127.0.0.1:8000/metrics` |

---

### RBI ingestion to LangGraph

With `AUTO_PIPELINE_ENABLED=true` (default) and `ORCHESTRATION_BACKEND=postgres` (default), ingestion saves the extracted document version and a `RUNNING` Graph A request in the **same PostgreSQL transaction**, reusing `orchestration_runs` from migration `0010`. It then notifies `app.tasks.run_regulatory_workflow_task` through Celery. Run the `worker` and `beat` services: the existing 30-second orchestration recovery job handles a lost notification or a worker restart. No additional table or migration is needed. Duplicate matching uploads remain unchanged, and persisted-corpus workflow identities are separated from legacy contract-input executions.

Graph A uses the real persisted ingestion/diff adapters and Verifier. Missing model credentials remain visibly degraded and require review; they are not silently replaced by a fully verified result. Publication can pause for an operator decision. No customer profile or tenant subscription is assumed: automatically ingested requests have no Graph B dispatch targets. A tenant can explicitly request profile-backed dispatch as described below; automatic tenant enrolment and verified human identity remain separate integration work. The legacy `/pipeline/trigger` endpoint is preserved and still runs its separate sequential pipeline; it is not this LangGraph path.

Global regulatory operations require **both** the normal `orchestration:read`/`orchestration:write` scope and the explicitly provisioned **`ingestion:write`** operator capability. This also applies to `POST /v1/orchestration/regulatory`. Ordinary `/v1/orchestration/runs/*` routes remain tenant-scoped and do not expose global runs.

| Operator endpoint | Purpose |
|---|---|
| `GET /v1/orchestration/regulatory/runs?status=PAUSED` | List global regulatory runs awaiting review |
| `GET /v1/orchestration/regulatory/runs/{id}` | Inspect a global regulatory run |
| `GET /v1/orchestration/regulatory/runs/{id}/history` | Read that run's events |
| `POST /v1/orchestration/regulatory/runs/{id}/resume` | Submit the existing review-decision request |
| `POST /v1/orchestration/regulatory/runs/{id}/retry` | Retry a failed global regulatory run |

These routes authorize an operator API key; supplied reviewer IDs/roles are **not** verified OIDC human identity. Do not grant the operator capability to ordinary tenant clients. Setting `ORCHESTRATION_BACKEND=sqlite` with automatic ingestion enabled is rejected rather than saving requests that the worker cannot recover; use `AUTO_PIPELINE_ENABLED=false` for manual-only ingestion in that configuration.

Pulling repository changes does not update existing images. After backing up local data, rebuild/restart the relevant services, for example `docker compose up --build -d api worker beat`. API startup applies the repository's migrations. Do not delete the PostgreSQL volume to update the application.

### Saved tenant profile to Graph B

The new explicit tenant path uses the existing PostgreSQL `reg_tenant_profiles`, workflow/checkpoint, event and dispatch-outbox tables; no migration is added. Use a tenant key with `orchestration:write` for writes and `orchestration:read` for status:

| Endpoint | Behavior |
|---|---|
| `PUT /v1/orchestration/profile` | Save tenant-supplied NBFC facts using the real Applicability agent schema; `id` must equal the authenticated tenant. Unknown facts stay unknown. |
| `GET /v1/orchestration/profile` | Read the authenticated tenant's saved profile. |
| `POST /v1/orchestration/assessments/from-regulatory` | Accept `{ "regulatory_workflow_id": "reg-...", "regulation": { ... } }`, load the published real Graph A event and saved profile, and durably queue Graph B (`202`). Caller-supplied events/profiles are rejected on this route. |
| `GET /v1/orchestration/events/{event_id}/dispatch` | Inspect tenant-scoped delivery status and the assessment workflow ID. `DISPATCHED` means handed to Graph B, not approved or closed. |
| `GET /v1/orchestration/runs/{workflow_id}` | Read persisted applicability, impact, verification, remediation and review state. |

The structured `regulation` is **explicit caller-authored input**, not automatically extracted or independently verified legal scope. It must use the real `RegulatoryDocument` schema in `Applicability-Agent/compli_core/models/regulation.py`: `id` equals the published corpus `document_id`; title/source URL match the persisted document; issue/effective dates and circular reference must be supplied. Its clauses must exactly cover the published changed clause IDs/text. Explicit document/clause scope criteria and supported affected business areas are required. Missing metadata, deleted-only changes without new text, contract-input publications and unapproved deterministic-only events fail visibly. This validation proves source-text linkage, not the correctness of scope rules or business-area assignments.

The first accepted profile/regulation snapshots and their hashes are frozen in the durable outbox and retained in Graph B state/audit history. Duplicate requests reuse delivery; different snapshots for the same event/tenant are rejected. Beat recovery drains accepted requests after a lost notification or restart. Failed assessments require the existing workflow retry endpoint before delivery retry. Impact/remediation remain in orchestration workflow state; this does not synchronize them into the separate `/v1/compliance/checks` or remediation-management APIs, create tickets in external systems, or prove closure. Existing contract-input endpoints remain available and separate. Automatic fan-out still needs an agreed tenant enrolment policy and trustworthy structured regulatory metadata.

For PowerShell, with `$headers` containing the tenant bearer key and files containing actual approved inputs:

```powershell
Invoke-RestMethod -Method Put -Uri 'http://127.0.0.1:8000/v1/orchestration/profile' -Headers $headers -ContentType 'application/json' -Body (Get-Content -Raw .\nbfc-profile.json)
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/v1/orchestration/assessments/from-regulatory' -Headers $headers -ContentType 'application/json' -Body (Get-Content -Raw .\assessment-request.json)
# Use event_id from the 202 response; then use assessment_workflow_id from dispatch status.
Invoke-RestMethod -Uri "http://127.0.0.1:8000/v1/orchestration/events/$eventId/dispatch" -Headers $headers
Invoke-RestMethod -Uri "http://127.0.0.1:8000/v1/orchestration/runs/$workflowId" -Headers $headers
```

Validation: `python -m pytest tests/test_tenant_assessment_integration.py tests/test_ingestion_langgraph.py -q`. The real PDF/PostgreSQL/authentication/restart case requires a disposable `COMPLYR_TEST_DATABASE_URL` whose database name starts with `complyr_test`; it applies and rolls back migrations. Never point it at application data. Without this variable, PostgreSQL execution is explicitly skipped. The test uses synthetic source documents and real agents with model credentials disabled, so it proves the degraded-mode review path rather than live model entailment or legal accuracy.

## 4. SDK Usage (Python & JS/TS)

Both SDKs use a single tenant-scoped API key (`Authorization: Bearer <key>`) and expose the same core operations: `watch`, `check`, `explain`, `map`, `remediate`, `evidence`, `kyc`, and `vendor`.

### Python SDK
```bash
pip install -e sdk/python
```

```python
from complyr import ComplyrClient

with ComplyrClient("http://127.0.0.1:8000", "YOUR_API_KEY") as client:
    # List regulatory sources or trigger a crawl
    sources = client.sources()

    # Check a product journey against current obligations
    result = client.check({
        "product": "personal_loan_dla",
        "journey": "onboarding",
        "vendor": "lsp_abc",
        "nbfc_layer": "middle_layer",
    })

    # Inspect vendor risk alerts
    alerts = client.vendor().alerts()

    # Generate a SHA-256 verified evidence bundle
    pack = client.evidence({"format": "zip"})
```

### JavaScript / TypeScript SDK
Located in `sdk/js/` (zero runtime dependencies; uses native `fetch` on Node 18+ and browsers):

```ts
import { ComplyrClient } from "./sdk/js/src/index";

const client = new ComplyrClient({
  baseUrl: "http://127.0.0.1:8000",
  apiKey: "YOUR_API_KEY",
});

const sources = await client.sources();
const alerts = await client.vendor().alerts();
```

---

## 5. Console & Web UI

Complyr ships two web interfaces:

1. **Built-in Console (`GET /console`):** Zero-build, self-contained HTML interface for Regulatory Radar, mobile-friendly Approvals, Evidence Exports, KYC/AML scenarios, and Vendor Risk. API keys stay strictly in `sessionStorage`.
2. **React / TypeScript Console SPA (`console-spa/`):** Modern dark-mode workspace with SSO (OIDC) login, side-by-side clause diffs, an interactive 8-hop Obligation Graph viewer, Market Standard clause templates & segment opt-outs, and Assurance Portal sampling & exception review.

```bash
cd console-spa
npm install
npm run dev
```

---

## 6. API Overview

Every endpoint (except `/health`, the static `/console` shell, and dev-only docs) requires `Authorization: Bearer <api-key>` with least-privilege `:read` or `:write` scopes. Unclassified routes fail closed (`403`).

| Domain | Endpoints | Description |
|---|---|---|
| **Ingestion & Corpus** | `POST /crawl`, `GET /v1/regulations/sources`, `GET /documents`, `GET /search` | Regulatory discovery, versioning, and full-text search |
| **Semantic Diff & Check** | `POST /diff/compare`, `POST /v1/compliance/check` | Clause-level diffs and NBFC applicability checks |
| **Obligation Graph & Fabric** | `/v1/graph/*`, `/v1/fabric/*` | 8-hop chain traversal and living compliance state |
| **Privacy RAG (PRAG)** | `/v1/prag/redact`, `/v1/prag/retrieve`, `/v1/prag/reason` | PII redaction, segregated retrieval, dual-rail reasoning |
| **Verification & Remediation** | `/v1/verify`, `/v1/compliance/remediate/*` | Grounded claim checks, approvals, actions, closure |
| **Exports & Vault** | `POST /v1/exports`, `GET /v1/exports/{id}/verify` | Hash-verified PDF/ZIP regulator & board packs |
| **KYC / V-CIP / AML** | `/v1/kyc/*` | V-CIP checks, periodic review, AML scenarios, sanctions, cases |
| **Vendor Risk** | `GET /v1/vendors`, `GET /v1/vendors/alerts`, `GET /v1/vendors/{id}/risk` | Continuous vendor risk scoring & review alerts |
| **Atlas Intake** | `/v1/atlas/*` | Brownfield document intake, confidence flags, human review |
| **Market Standard** | `/v1/market-standard/*` | k-anonymous peer benchmarks, clause library, opt-outs |
| **Assurance Portal** | `/v1/assurance/*` | Time-bound grants, audit sampling, exception review |
| **Sovereign & Connectors** | `/v1/sovereign/*`, `/v1/connectors/*` | Deployment-tier policy, private models, connector validation |
| **Shadow Run** | `POST /v1/shadow-run/scorecard` | 90-day comparison & CRO Shadow Scorecard |

---

## 7. Security, Privacy & Sovereign Deployment

### Sanctions screening availability

`POST /v1/kyc/sanctions/screen` returns `verdict: "SCREENING_UNAVAILABLE"`, `screening_status: "UNAVAILABLE"` and `human_review_required: true` if the provider is missing, fails, or violates the provider response contract. `unavailable_reason` is a sanitized code: `PROVIDER_NOT_CONFIGURED`, `PROVIDER_ERROR`, or `INVALID_PROVIDER_RESPONSE`. The endpoint still returns HTTP `200` for this structured outcome; clients must inspect the body and must not interpret transport success or an empty `matches` list as clearance. A successful provider call with no matches remains `CLEAR` with `screening_status: "COMPLETED"`. Caller-supplied false-positive rationale cannot override unavailable screening. This guard does not configure a live provider or verify reviewer identity.

The response adds `screening_status` and `unavailable_reason`; newly generated receipt hashes include both fields. Previously stored receipts are not rewritten.

### Platform controls

- **Multi-Tenant Isolation:** Tenant-bound API keys (never trusting `X-Tenant-ID`), application-level filtering, and native **PostgreSQL Row-Level Security (RLS)** policies (`0012`–`0016`) enforced per transaction via `app.db.set_tenant_context()` / `tenant_session()`. Assurance grant verification enforces tenant match and requires the `X-Assurance-Token` header (query-string tokens disabled).
- **Human Authentication (OIDC/MFA):** HTTPS-only, TTL-cached JWKS verification supporting Keycloak, Auth0, and Microsoft Entra ID (`app/oidc_auth.py`), with MFA claim checks and role-to-scope RBAC.
- **Hardened Ingestion & Containers:** HTTPS domain allowlists with per-hop SSRF/DNS validation, `defusedxml`, PDF page/pixel/OCR timeout caps, atomic write-once storage with SHA-256 verification, JSON-only Celery serialization, sliding-window rate limiting (memory or Redis), non-root container (`10001:10001`), read-only rootfs, and dropped Linux capabilities.
- **Automated Security & Integration CI:** Every commit to `main` is verified against live `postgres:16-alpine` and `redis:7-alpine` integration tests as well as SAST, SCA, secret, Dockerfile, and container vulnerability scanning (Bandit, Semgrep, `pip-audit`, Gitleaks, Hadolint, and Trivy) with hash-pinned dependencies (`requirements.lock`) and zero open Dependabot alerts.
- **Four Sovereign Deployment Tiers (`app/sovereign/`):**
  - **Complyr Cloud:** India-resident hosted tier for fast onboarding.
  - **India VPC:** Customer-owned AWS/Azure/GCP India region (`ap-south-1`, `ap-south-2`).
  - **BYOC / On-Prem:** Full stack inside customer infrastructure using private open models (`Llama 3`, `Gemma 2`) with external LLM egress blocked.
  - **Hybrid:** Central regulatory intelligence with all tenant policies, contracts, and customer artifacts kept inside the customer's boundary.
- **Optional Presidio NER Image:** Build with `docker build --target ner -t complyr-api:ner .` to include `requirements-ner.txt` and spaCy model weights for unstructured free-text PII redaction.

---

## 8. Production Deployment & Operations

- **Infrastructure as Code (`deploy/terraform/`):** Provisions an India-region (`ap-south-1` / `ap-south-2`) KMS CMK, S3 Object Lock (`COMPLIANCE` mode) bucket, Secrets Manager placeholders, and CloudWatch log groups with **180-day** minimum retention for CERT-In alignment *(verify statutory requirements with compliance counsel)*.
- **Least-Privilege Database Roles:** Apply `deploy/postgres/init-roles.sql` to separate `complyr_migrator` (DDL/Alembic) from `complyr_app` (`SELECT`, `INSERT`, `UPDATE` only).
- **Observability & Alerting (`deploy/observability/`):** Prometheus scrape config (`prometheus.yml`), alert rules (`alerts.yml`), and PagerDuty/Slack routing (`alertmanager.yml`) using mounted secret files, paired with structured JSON logs and W3C `traceparent` propagation.
- **Key Operational Scripts (`scripts/`):**
  - `bash scripts/lock_deps.sh` — generate hash-pinned `requirements.lock` and run `pip-audit --strict`.
  - `bash scripts/backup_and_verify.sh` — create a `pg_dump` backup with SHA-256 checksum and verify restore readability.
  - `python scripts/verify_feeds.py` — check DNS/SSRF allowlists and reachability of optional regulatory sources.
- **API Key Management CLI:**
  ```bash
  docker compose exec api python -m app.auth_cli list-keys --tenant-id acme-finance
  docker compose exec api python -m app.auth_cli rotate-key --key-id <id> --expires-in-days 90
  docker compose exec api python -m app.auth_cli revoke-key --key-id <id>
  ```

---

## 9. Running Tests

### Unit & Policy Suites (Host Python)
```bash
python -m pytest tests/test_enterprise_additions.py tests/test_ai_evals_and_industry_controls.py tests/test_remaining_spec_depth.py tests/test_production_hardening.py tests/test_cloud_and_observability.py tests/test_authorization.py -v
python -m pytest Applicability-Agent/tests/ -v
```

### Full PostgreSQL / Redis / Docker Acceptance
Run inside Docker (or via GitHub Actions `.github/workflows/integration.yml` and `.github/workflows/security.yml`):
```bash
docker build -t complyr-atlas-complete-validation:local .
python tests/atlas_docker_acceptance.py
```

### PDF Parser Fuzzing (Optional)
```bash
python tests/fuzz_pdf_parser.py
```

---

## 10. Repository Structure

```text
app/                  FastAPI API, auth, security, ingestion, LLM runtime, Obligation Graph, PRAG,
                      exports, KYC/AML, vendor risk, Atlas intake, Market Standard, Assurance Portal,
                      sovereign tiers, connectors, Shadow Run, console, alerts, metrics, evals
Applicability-Agent/  NBFC applicability & impact analysis sidecar service
compliance/           On-demand compliance check orchestration
regulatory/           Persistent Regulation API & SQLAlchemy repositories
orchestration/        Two-tier LangGraph orchestration & PostgreSQL persistence
verifier_agent/       Grounded-or-silent claim verification agent (batched entailment)
team3_remediation/    Remediation planning, closure & human review workflows
alembic/              Database migrations (0001_initial_schema -> 0016_kyc_case_files)
sdk/                  Python (sdk/python/) & JS/TS (sdk/js/) single-API-key SDKs
console-spa/          React/TypeScript dark-mode Console SPA
deploy/               Terraform IaC, PostgreSQL role SQL, Prometheus & Alertmanager configs
scripts/              Dependency locking, backup verification & feed smoke checks
tests/                Unit, integration, security, eval, acceptance & fuzzing suites
.github/workflows/    Security scanning & live PostgreSQL/Redis integration CI
```

## 11. Current Limitations & What Remains

- **Free-text person names & Devanagari PII:** Context-scoped DOB, PAN, IFSC, bank accounts, UPI, phone, email, and Aadhaar (including Verhoeff + NFKC/zero-width normalization) are redacted deterministically. Free-text person names, street addresses, and Devanagari text pass through in default regex-only mode (`PRAG_NER_ENABLED=false`); build with `--target ner` and set `PRAG_NER_ENABLED=true` for Presidio NER redaction.
- **External integrations:** Live `fatf_updates` and `mca_notifications` return HTTP `403` to automated clients; `6/8` opt-in feeds are live (`rbi_faqs`, `rbi_draft_directions`, `rbi_press_releases`, `pmla_fiu_ind`, `dpdp_meity`, `sebi_circulars`). Wire-level OAuth/API clients for customer-selected connectors (§8.5) and live OpenSanctions/UN/OFAC/UAPA delta feeds require vendor credentials.
- **Production & pilot readiness:** Run staging load/stress/soak tests (100–1,000 concurrent users with PgBouncer, `RATE_LIMIT_BACKEND=redis`, `LLM_CACHE_BACKEND=redis`, and S3 WORM), bind human-review approvals to verified OIDC/authenticated user IDs (current reviewer-name check blocks exact case-insensitive duplicates but can be bypassed by whitespace/Unicode variants or distinct names), apply `deploy/terraform/` in AWS `ap-south-1`/`ap-south-2`, connect a live OIDC/MFA provider, finalize DPDP erasure vs statutory retention rules, add NIC/NPL NTP sync + CERT-In 6-hour incident workflows, and complete independent VAPT, SOC 2 Type II / ISO 27001, and Indian compliance-counsel sign-off.

---

*Note: Statutory thresholds, retention periods, and regulatory interpretations referenced in defaults are engineering configurations and must be verified with qualified Indian compliance counsel before production use.*
