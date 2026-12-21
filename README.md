# Complyr — The Compliance Operating System for Indian NBFCs

**AI-native, API-first Regulatory Change to Control platform for Indian Non-Banking Financial Companies (NBFCs).**

Complyr continuously ingests Reserve Bank of India (RBI) circulars, Master Directions, and notifications (plus opt-in PMLA/FIU-IND, DPDP/MeitY, FATF, MCA, and SEBI feeds), detects semantic changes in obligations, determines NBFC-layer applicability and operational impact, verifies every claim against exact source citations ("grounded or silent"), maps obligations across a living compliance fabric, supports Atlas document intake with human review, protects personal data via Privacy RAG (PRAG), and produces executable, human-approved remediation plans backed by a tamper-evident Audit Evidence Vault.

> **Claims & Naming Discipline:** Complyr guarantees **zero unsupported conclusions released without citation and human review** (not "zero hallucinations"). On sovereign tiers (`india_vpc`, `byoc`, `hybrid`), customer data and model inference stay inside the approved boundary. External auditor access is named the **Assurance Portal** (never "RBI Node") and implies no official RBI affiliation.

---

## Table of Contents

1. [Overview & Progress Snapshot](#1-overview--progress-snapshot)
2. [Architecture (5 Layers & 8 Agents)](#2-architecture-5-layers--8-agents)
3. [Key Capabilities Implemented](#3-key-capabilities-implemented)
4. [Quick Start (Local & Docker)](#4-quick-start-local--docker)
5. [One-API-Key SDK & Console](#5-one-api-key-sdk--console)
6. [Security, Privacy & Compliance Controls](#6-security-privacy--compliance-controls)
7. [Testing, Fuzzing & CI](#7-testing-fuzzing--ci)
8. [What Is Left (Verified Against Spec)](#8-what-is-left-verified-against-spec)
9. [Repository Structure](#9-repository-structure)
10. [Operations CLI & Scripts](#10-operations-cli--scripts)

---

## 1. Overview & Progress Snapshot

All cohort pull requests (**PRs #1–#14**) are merged into `main`. All core specification capabilities (§3.1, §5.1, §6, §7), all six strategic enterprise additions (§8.1–8.6), and repo-side security/cloud/IaC hardening are implemented in code.

| Area (Spec Reference) | Status | Key Modules |
|---|---|---|
| **Multi-Agent Core** (§5.1: 8 agents) | **Done** | `app/`, `app/semantic_diff/`, `Applicability-Agent/`, `verifier_agent/`, `team3_remediation/`, `orchestration/` |
| **Unified API, Auth & 18 RBAC Domains** (PRs #8–#9) | **Done** | `app/main.py`, `app/auth_middleware.py`, `app/authorization.py`, `app/auth_cli.py` |
| **Persistent Regulation API & PDF/ZIP Exports** (Phase 1) | **Done** | `regulatory/orm_models.py`, `regulatory/pg_repositories.py`, `app/exports/` |
| **Audit Evidence Vault & Closure** (PR #10) | **Done** | `app/audit_vault.py`, `team3_remediation/` |
| **Durable Jobs & Two-Tier Orchestration** (PRs #6, #12, #14) | **Done** | `orchestration/pg_store.py`, `regulatory/job_manager.py`, Alembic `0009`–`0010` |
| **Obligation Graph & Compliance Fabric** (§3.1, L3–L4) | **Done** | `app/obligation_graph/`, Alembic `0007` |
| **Privacy RAG (PRAG), Dual-Rail & Presidio NER** (§3.1, Phase 2) | **Done** | `app/prag/` (`redactor.py`, `ner.py`, `policy.py`, `retriever.py`, `dual_rail.py`) |
| **Expanded Regulatory Corpus** (§3.1, Phase 3) | **Done** | `app/sources.py`, `scripts/verify_feeds.py` |
| **OIDC/MFA/JWKS & Alerting/DLQ** (§5 L1, Phase 4) | **Done** | `app/oidc_auth.py`, `app/alerts.py`, `app/alerts_dlq.py` |
| **KYC / V-CIP / AML & Sanctions Normalizer** (§7, Phase 5) | **Done** | `app/kyc/` (`service.py`, `router.py`, `sanctions_feed.py`) |
| **Continuous Vendor Risk** (§6, Phase 6) | **Done** | `app/vendor/` |
| **One-API-Key SDKs & Console UI** (§5 L1, §6, Phase 7) | **Done** | Python SDK (`sdk/python/`), JS/TS SDK (`sdk/js/`), built-in HTML Console (`app/console/`), and React/TypeScript Console SPA (`console-spa/`) |
| **Atlas Intake Layer** (§8.1, PR #14 + Ext) | **Done (Core + Ext)** | `app/atlas/` (incl. `extensions.py`), Alembic `0011_atlas_intake` |
| **Market Standard** (§8.2, `k >= 10`) | **Done (Code)** | `app/market_standard/` (benchmarking, templated peer clause library, per-segment opt-outs) |
| **Assurance Portal** (§8.3, Read-Only Grants) | **Done (Code)** | `app/assurance_portal/` (time-bound grants, reproducible sampling, exception review, `controls.py`) |
| **Sovereign Deployment (BYOC / Private Models)** (§8.4) | **Done (Code)** | `app/sovereign/` (`cloud`, `india_vpc`, `byoc`, `hybrid`; Llama 3 / Gemma 2) |
| **Native Lending Connectors Catalog** (§8.5, 18 connectors) | **Done (Catalog)** | `app/connectors/` (registry, allowlist & secret-ref validation) |
| **90-Day Shadow Run & CRO Scorecard** (§8.6) | **Done (Code)** | `app/shadow_run/` |
| **Security, RLS, Observability & Cloud IaC** (§11–§12) | **Done (Code & IaC)** | `app/security.py`, `app/rate_limit.py`, `app/metrics.py`, `app/observability.py`, `app/maker_checker.py`, `app/evals/`, `app/secrets_provider.py`, `app/storage_s3.py`, Alembic `0012`, `deploy/`, `.github/workflows/` |

---

## 2. Architecture (5 Layers & 8 Agents)

| Layer | Responsibility | Implementation |
|---|---|---|
| **L1 — Experience** | REST API, one-API-key SDKs, web Console, mobile approvals, Slack/Teams alerts | `app/main.py`, `sdk/python/`, `sdk/js/`, `app/console/`, `app/alerts.py`, `app/alerts_dlq.py` |
| **L2 — Atlas Intake** | Brownfield document intake, parsing, confidence routing, human review | `app/atlas/` (`models.py`, `parsers.py`, `service.py`, `extensions.py`, `router.py`) |
| **L3 — Intelligence** | Regulatory corpus, Obligation Graph, PRAG, Sovereign models, multi-agent reasoning | `app/crawler.py`, `app/obligation_graph/`, `app/prag/`, `app/sovereign/`, `orchestration/` |
| **L4 — Compliance Fabric** | Living tenant state: policies, journeys, vendors, consent logs, data flows, tickets, approvals | `app/obligation_graph/`, `app/kyc/`, `app/vendor/`, `team3_remediation/` |
| **L5 — Assurance** | Tamper-evident Evidence Vault, PDF/ZIP exports, Market Standard, Assurance Portal | `app/audit_vault.py`, `app/exports/`, `app/market_standard/`, `app/assurance_portal/` |

**Eight specialized agents (§5.1):** Ingestion (`app/crawler.py`, `app/extract.py`), Semantic Diff (`app/semantic_diff/`), Applicability (`Applicability-Agent/` sidecar), Impact (`Applicability-Agent/`), Verifier (`verifier_agent/`), Remediation (`team3_remediation/`), Audit (`app/audit_vault.py`, `app/exports/`), and Human Review (`orchestration/`, `app/maker_checker.py`).

---

## 3. Key Capabilities Implemented

- **Unified FastAPI & RBAC (`app/main.py`, `app/authorization.py`):** 18 fail-closed scope domains (`documents`, `ingestion`, `pipeline`, `diff`, `verification`, `remediation`, `orchestration`, `applicability`, `graph`, `prag`, `exports`, `kyc`, `vendor`, `market_standard`, `assurance`, `sovereign`, `connectors`, `shadow_run`). `X-Tenant-ID` is ignored for authentication.
- **Alembic Migrations (`0001`–`0012`, single linear head):** Ingestion/diffs/auth (`0001`–`0004`), Audit Vault & remediation closure (`0005`–`0006`), Obligation Graph & Fabric (`0007`), Persistent Regulation API & Exports (`0008`), Durable Background Jobs (`0009`), PostgreSQL Orchestration (`0010`), Atlas Intake (`0011`), and native PostgreSQL Row-Level Security (`0012`).
- **Regulatory Ingestion & Expanded Corpus (`app/crawler.py`, `app/sources.py`):** Daily RBI crawling via 1 RSS feed + 3 HTML listing pages (master directions, notifications, NBFC notifications), `defusedxml`, CAPTCHA detection, atomic write-once PDF storage, plus 8 opt-in sources (RBI FAQs/drafts/press releases, PMLA/FIU-IND, DPDP/MeitY, FATF, MCA, SEBI).
- **Obligation Graph & Living Fabric (`app/obligation_graph/`):** Full 8-hop chain traversal (`OBLIGATION → APPLIES_TO → CONTROL → EVIDENCE → OWNER → SYSTEM → RISK → DEADLINE`), canonical node protection (`ingestion:write`), and tokenized append-only consent logs.
- **Privacy RAG (PRAG) & Dual-Rail (`app/prag/`):** HMAC-pseudonymized Indian PII regex redaction (`EMAIL`, `PAN`, `IFSC`, `BANK_ACCOUNT`, `AADHAAR`, `PHONE`, `UPI`) + optional Microsoft Presidio NER (`requirements-ner.txt`, `docker build --target ner`), deny-by-default PBAC, segregated retrieval, dual-rail signal labels, and Verifier gate.
- **Enterprise Modules (§8.1–8.6):** Atlas extensions (semantic/vision interface + reviewer RBAC), Market Standard (`k >= 10` k-anonymity benchmarking), Assurance Portal (read-only time-bound hashed tokens, max 30 days), Sovereign Deployment (`cloud`, `india_vpc`, `byoc`, `hybrid` with zero-egress enforcement), 18-connector lending catalog with SSRF/secret-ref validation, and 90-Day Shadow Run CRO Scorecard.
- **Industry Controls:** Alert retry/exponential backoff + DLQ (`app/alerts_dlq.py`), sanctions normalizer (`OPENSANCTIONS`, `UN`, `OFAC`, `UAPA_MHA`), W3C `traceparent` + structured JSON logging (`app/observability.py`), maker-checker enforcement (`app/maker_checker.py`), golden AI evaluation + PII canary red-team harness (`app/evals/harness.py`), and SOC 2 / ISO 27001 / CERT-In / DPDP / RBI control matrix (`app/assurance_portal/controls.py`).

---

## 4. Quick Start (Local & Docker)

```powershell
Copy-Item .env.example .env
# Set strong POSTGRES_PASSWORD, REDIS_PASSWORD, PRAG_REDACTION_SECRET, and optional NVIDIA_API_KEY
docker compose up --build -d
```

- **Console & Mobile Approvals:** `http://127.0.0.1:8000/console`
- **Interactive API Docs:** `http://127.0.0.1:8000/docs` (enabled only when `COMPLYR_ENV=development`)
- **Prometheus Metrics:** `http://127.0.0.1:8000/metrics` (gated by `METRICS_PUBLIC=true`)
- **Applicability Sidecar:** `http://127.0.0.1:8001`
- **Optional Presidio NER Image:** `docker build --target ner -t complyr-api:ner .`

---

## 5. One-API-Key SDK & Console

Both SDKs expose the 8 core capabilities (`watch`, `check`, `explain`, `map`, `remediate`, `evidence`, `kyc`, `vendor`) over `Authorization: Bearer <api-key>`:

- **Python SDK (`sdk/python/`):** `pip install -e sdk/python`
  ```python
  from complyr import ComplyrClient
  with ComplyrClient("http://127.0.0.1:8000", "YOUR_KEY") as c:
      print(c.sources())
      print(c.vendor().alerts())
  ```
- **JS/TS SDK (`sdk/js/`):** zero runtime dependencies (uses native `fetch` on Node 18+ and browsers).
- **Web Console & React SPA (`app/console/`, `console-spa/`):** built-in self-contained HTML shell at `GET /console` (`Cache-Control: no-store`, zero external CDNs, `textContent`-only DOM rendering, key kept strictly in `sessionStorage`), plus an optional dark-mode React/TypeScript SPA (`console-spa/`) with sidebar navigation, KPI strip, OIDC SSO login, side-by-side clause diffs, interactive 8-hop Obligation Graph SVG, Market Standard clause templates/opt-outs, and Assurance Portal sampling & exception review (`cd console-spa && npm install && npm run dev`).

---

## 6. Security, Privacy & Compliance Controls

- **Application Security:** Strict SSRF/DNS/redirect/size guards (`app/security.py`), security headers + CSP + HSTS, `defusedxml`, PyMuPDF/Tesseract pixel/page/timeout caps, Celery JSON-only + task time limits, and sliding-window rate limiting with optional Redis backend (`app/rate_limit.py`).
- **Database Isolation:** Tenant-scoped SQLAlchemy queries + native PostgreSQL Row-Level Security (`alembic/versions/0012_postgres_rls_policies.py`) + least-privilege role separation (`deploy/postgres/init-roles.sql`: `complyr_migrator` vs `complyr_app`).
- **Container & Cloud IaC:** Non-root user (`10001:10001`), read-only rootfs, dropped capabilities, `127.0.0.1`-bound ports, India-region (`ap-south-1`/`ap-south-2`) Terraform IaC (`deploy/terraform/`) for KMS CMK, S3 Object Lock (`COMPLIANCE`), Secrets Manager placeholders, and 180-day CERT-In CloudWatch log retention.
- **Observability & Alerting:** `app/metrics.py`, `deploy/observability/prometheus.yml`, `alerts.yml`, `alertmanager.yml` (PagerDuty + Slack via mounted secret files), and `app/secrets_provider.py` (Env / AWS Secrets Manager / HTTPS Vault KV v2).

---

## 7. Testing, Fuzzing & CI

**Verified on host Python (`Python 3.13.3`):**
- Full host-compatible suite (`300` base + `4` production hardening + `3` cloud/observability + `6` enterprise additions + `6` AI evals/industry controls + `3` remaining spec depth): **`322 passed, 1 skipped, 0 failed`**
- `Applicability-Agent/tests/`: **`65 passed, 0 failed`**
- Post-PR #14 Atlas/hardening/auth run: **`83 passed, 19 skipped`** (`19` Postgres-only parametrized cases; `5` Atlas tests require Docker-only packages `openpyxl`, `fitz`, `celery`)
- Alembic chain (`0001` → `0012_postgres_rls_policies`): **linear, unbroken**
- RBAC scope check: **`0` unclassified or invalid routes**

**Run locally:**
```powershell
python -m pytest tests/test_enterprise_additions.py tests/test_ai_evals_and_industry_controls.py tests/test_production_hardening.py tests/test_cloud_and_observability.py tests/test_authorization.py -v
python -m pytest Applicability-Agent/tests/ -q
```

**Isolated Docker acceptance (PR #14 Atlas):**
```sh
docker build -t complyr-atlas-complete-validation:local .
python tests/atlas_docker_acceptance.py
```

**Docker-only test files** (run inside `.github/workflows/integration.yml` against `postgres:16-alpine` & `redis:7-alpine`): `app/semantic_diff/test_engine.py`, `tests/test_hitl.py`, `tests/test_orchestration.py`, `tests/test_regulatory_api.py`, `tests/test_validation.py`, `tests/test_durable_jobs.py`, `tests/test_postgres_orchestration.py`, `tests/test_atlas_live_worker.py`, and full `tests/test_atlas.py`.

**GitHub Actions Workflows:**
- `.github/workflows/security.yml` — Bandit, Semgrep, `pip-audit`, Gitleaks, Hadolint, Trivy (`HIGH`/`CRITICAL` fail), ZAP baseline, SARIF upload.
- `.github/workflows/integration.yml` — PostgreSQL 16 + Redis 7 services, `alembic upgrade head`, full `pytest` suite, and `docker build --target base`.
- PDF fuzzing harness: `tests/fuzz_pdf_parser.py` (Atheris-compatible).

---

## 8. What Is Left (Verified Against Spec)

All core spec modules (§3–§8) are implemented in code. What remains requires **external services, live credentials, deeper UI/connector wiring, or human/legal sign-off**:

1. **Supply-chain & CI execution:** Run `bash scripts/lock_deps.sh` on a networked host to generate hash-pinned `requirements.lock` and clear Dependabot alerts (60 previously reported on `origin/main`), then push to confirm `.github/workflows/integration.yml` and `security.yml` green on GitHub Actions.
2. **Cloud provisioning & live IdP:** Run `terraform init && terraform apply` in `deploy/terraform/` with AWS credentials (`ap-south-1`/`ap-south-2`), populate Secrets Manager/Vault, apply `deploy/postgres/init-roles.sql`, and connect a live Keycloak/Auth0/Entra JWKS endpoint.
3. **Live external integrations:** Run `python scripts/verify_feeds.py` for the 8 opt-in regulatory feeds, connect live OpenSanctions/UN/OFAC/UAPA delta feeds, implement wire-level OAuth/API clients for priority connectors (§8.5: SharePoint, FinnOne/Lentra, Karza/Signzy/Perfios/IDfy, Jira/ServiceNow), and hook up live PagerDuty/Slack alertmanager secrets.
4. **Independent assurance & legal review:** Third-party VAPT/pen test, scheduled PITR backup restore drills, SOC 2 Type II / ISO 27001 audit certification, and formal Indian compliance-counsel sign-off on all statutory thresholds (RBI, PMLA, DPDP Act 2023, CERT-In 180-day logs).

---

## 9. Repository Structure

```text
app/                  FastAPI API, auth, security, crawler, graph, PRAG, exports, KYC, vendor,
                      Atlas intake, Market Standard, Assurance Portal, Sovereign, Connectors,
                      Shadow Run, Console, DLQ alerts, metrics, observability, maker-checker, evals
Applicability-Agent/  NBFC applicability & impact sidecar service (port 8001)
compliance/           On-demand compliance check orchestration
regulatory/           Persistent Regulation API & SQLAlchemy repositories
orchestration/        Two-tier LangGraph orchestration & PostgreSQL store
verifier_agent/       Grounded-or-silent verification agent
team3_remediation/    Remediation planning, closure & human review workflows
alembic/              Linear schema migrations (0001_initial_schema -> 0012_postgres_rls_policies)
sdk/                  Unified Python (sdk/python/) & JS/TS (sdk/js/) SDKs
console-spa/          React/TypeScript dark-mode Console SPA (diffs, graph, SSO, Market Standard, Assurance)
deploy/               Terraform IaC (ap-south-1), Postgres RLS/roles SQL, Prometheus/Alertmanager
scripts/              lock_deps.sh, backup_and_verify.sh, verify_feeds.py
tests/                Unit, integration, security, eval, acceptance & fuzzing suites
.github/workflows/    security.yml & integration.yml
```

---

## 10. Operations CLI & Scripts

```powershell
# Tenant & API-key lifecycle
docker compose exec api python -m app.auth_cli create-key --tenant-id acme-finance --tenant-name "Acme Finance" --key-name integration
docker compose exec api python -m app.auth_cli list-keys --tenant-id acme-finance
docker compose exec api python -m app.auth_cli rotate-key --key-id <key-id> --key-name integration-2027 --expires-in-days 90
docker compose exec api python -m app.auth_cli revoke-key --key-id <key-id>
```

- `bash scripts/lock_deps.sh` — generate hash-pinned `requirements.lock` and run `pip-audit --strict`.
- `bash scripts/backup_and_verify.sh` — `pg_dump`, SHA-256 checksum, and `pg_restore --list` verification.
- `python scripts/verify_feeds.py` — SSRF-guarded connectivity check for the 8 opt-in regulatory sources.
