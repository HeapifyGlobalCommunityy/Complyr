# Complyr — Internal Engineering Documentation

> Internal engineering status, architecture map, PR/phase history, verification matrix, and remaining external-execution checklist. For the public product overview, see [README.md](README.md).

---

## Table of Contents

1. [Project Status Snapshot](#1-project-status-snapshot)
2. [PR & Implementation History](#2-pr--implementation-history)
3. [Alembic Migration Chain](#3-alembic-migration-chain)
4. [RBAC Scope Catalog (18 Domains)](#4-rbac-scope-catalog-18-domains)
5. [Verified Test Matrix](#5-verified-test-matrix)
6. [Remaining External Execution Checklist](#6-remaining-external-execution-checklist)
7. [Known Environment Constraints & Notes](#7-known-environment-constraints--notes)
8. [Key Internal Commands](#8-key-internal-commands)

---

## 1. Project Status Snapshot

| Area (Spec Reference) | Status | Primary Code Paths |
|---|---|---|
| **Multi-Agent Core** (§5.1: 8 agents) | Done | `app/`, `app/semantic_diff/`, `Applicability-Agent/`, `verifier_agent/`, `team3_remediation/`, `orchestration/` |
| **Unified API, Auth & Scopes** | Done | `app/main.py`, `app/auth_middleware.py`, `app/authorization.py`, `app/auth_cli.py` |
| **Persistent Regulation API & Export Bundles** | Done | `regulatory/orm_models.py`, `regulatory/pg_repositories.py`, `app/exports/` |
| **Audit Evidence Vault & Closure** | Done | `app/audit_vault.py`, `team3_remediation/` |
| **Durable Jobs & Two-Tier Orchestration** | Done | `orchestration/pg_store.py`, `regulatory/job_manager.py` |
| **Obligation Graph & Compliance Fabric** | Done | `app/obligation_graph/` |
| **Privacy RAG (PRAG), Dual-Rail & Presidio NER** | Done | `app/prag/` (`redactor.py`, `ner.py`, `policy.py`, `retriever.py`, `dual_rail.py`) |
| **Expanded Regulatory Corpus** | Done | `app/sources.py`, `scripts/verify_feeds.py` |
| **OIDC/MFA/JWKS & Alerting/DLQ** | Done | `app/oidc_auth.py`, `app/alerts.py`, `app/alerts_dlq.py` |
| **KYC / V-CIP / AML & Sanctions Normalizer** | Done | `app/kyc/` (`service.py`, `router.py`, `sanctions_feed.py`) |
| **Continuous Vendor Risk** | Done | `app/vendor/` |
| **One-API-Key SDKs & Console UIs** | Done | `sdk/python/`, `sdk/js/`, `app/console/`, `console-spa/` |
| **Atlas Intake Layer** (§8.1) | Done (Core + Ext) | `app/atlas/` (incl. `extensions.py`) |
| **Market Standard** (§8.2, `k >= 10`) | Done (PostgreSQL) | `app/market_standard/` (`orm_models.py`, `pg_service.py`, clause templates, per-segment opt-outs) |
| **Assurance Portal** (§8.3) | Done (PostgreSQL) | `app/assurance_portal/` (`orm_models.py`, `pg_service.py`, grants, sampling, exceptions, `controls.py`) |
| **Sovereign Deployment** (§8.4) | Done (Code) | `app/sovereign/` (`cloud`, `india_vpc`, `byoc`, `hybrid`; Llama 3 / Gemma 2) |
| **Native Lending Connectors** (§8.5) | Done (Catalog) | `app/connectors/` (18 connectors, allowlist & secret-ref validation) |
| **90-Day Shadow Run & CRO Scorecard** (§8.6) | Done (Code) | `app/shadow_run/` |
| **Security, RLS, Observability & IaC** | Done (Code & IaC) | `app/security.py`, `app/rate_limit.py`, `app/metrics.py`, `app/observability.py`, `app/maker_checker.py`, `app/evals/`, `app/secrets_provider.py`, `app/storage_s3.py`, `deploy/`, `.github/workflows/` |

---

## 2. PR & Implementation History

- **Cohort PRs merged into `main` (PRs #1–#14):**
  - `#1` Ingestion Agent (`app/`)
  - `#2` Semantic Differentiator (`app/semantic_diff/`)
  - `#3` Verifier Agent (`verifier_agent/`)
  - `#4` Remediation & Human Review (`team3_remediation/`)
  - `#5` Applicability Agent (`Applicability-Agent/` sidecar)
  - `#6` Two-tier LangGraph Orchestration (`orchestration/`)
  - `#7` Workflow management & semantic diff updates
  - `#8` Tenant-bound API-key authentication & scopes
  - `#9` Regulation & on-demand compliance APIs (`regulatory/`, `compliance/`)
  - `#10` Audit Evidence Vault & remediation closure (`app/audit_vault.py`)
  - `#11` Database & business logic persistence
  - `#12` HITL review workflow (`PAUSED`/role validation, `CHANGES_REQUESTED` loop)
  - `#13` Closed (superseded by `#14`)
  - `#14` Atlas intake review, durable background jobs & PostgreSQL orchestration (`b2a77be`)
- **Post-merge internal phases implemented locally:**
  - Canonical Obligation Graph & Compliance Fabric (`app/obligation_graph/`)
  - Privacy RAG (PRAG) & Dual-Rail Reasoning (`app/prag/`)
  - Security hardening & DevSecOps CI (`app/security.py`, hardened `Dockerfile`/`docker-compose.yml`, `.github/workflows/security.yml`, `.pre-commit-config.yaml`)
  - Roadmap Phases 1–7: Persistent Regulation API + Exports, Presidio NER, Expanded Corpus, OIDC/MFA & Alerts, KYC/V-CIP/AML, Continuous Vendor Risk, Unified Python/JS SDKs & Console
  - Production & Cloud Hardening: Integration CI (`.github/workflows/integration.yml`), Rate Limiter (`app/rate_limit.py`), `ner` Docker target, `JWKSClient`, S3 Object Lock adapter, DB roles SQL, Prometheus metrics & Alertmanager, Secrets Manager/Vault adapter, India-region Terraform IaC, `scripts/lock_deps.sh`
  - Strategic Enterprise Additions (§8.1–8.6) & Industry Controls (DLQ, sanctions normalizer, PostgreSQL RLS `0012`, W3C `traceparent`/JSON logs, backup verification script, maker-checker, AI eval/PII red-team harness, PDF fuzz harness, control matrix)
  - Remaining spec depth: Market Standard clause library & opt-outs, Assurance Portal sampling & exceptions, upgraded React/TypeScript `console-spa/`
  - **PR #16 — Reliability Hardening (merged into `main` at `299b9bc`):**
    - `6c0ef3e` Task 1: Replaced retired `nvidia/llama-3.1-nemotron-70b-instruct` & `meta/llama-3.3-70b-instruct` defaults with `nvidia/nemotron-3.5-lightning-30b-a3b` (generator) & `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` (verifier); enforced `VERIFIER_MODEL != NEMOTRON_MODEL`; surfaced `used_heuristic_fallback` in logs & job metadata.
    - `369d027` Task 2: Removed `"complyr-prag-default-key"`, required `PRAG_REDACTION_SECRET` at startup (fail-closed), added Verhoeff Aadhaar validation + sensitive 12-digit `ACCOUNT_ID` fallback, dot-separated Aadhaar, oddly grouped phones, and `"account number is ..."`.
    - `ea3da7a` Task 3: Added 6-stage E2E test (`tests/test_task3_e2e_pipeline.py`) + 5 LLM failure-mode tests (`model_down`, `timeout`, `bad_json`, `missing_changes_key`, `truncated_response`).
    - `20b0ad5` Task 4: Added `app/llm_runtime.py` (structured token/latency logging, tenant-safe LRU/TTL cache, reused `AsyncOpenAI` client with timeout & exponential backoff) and `entail_claims_batched` in `verifier_agent/verifier/llm_checks.py`.
    - `179144c` Context-scoped DOB redaction (`DOB`, `date of birth`, `d.o.b.`, `born on`, `birth date`), `.trivyignore` for verified stale `CVE-2025-47273` (`setuptools-84.2.1` installed), and doc updates.
    - `02efe59` Redundancy cleanup (`Applicability-Agent/requirements.txt` pins aligned to root; `xml.etree.ElementTree` fallback removed in `app/crawler.py`) and semantic diff cache isolation fix (`33/33` passing in CI).
  - **PostgreSQL Persistence & Green CI on `main`:**
    - `67c205d` Migrated Market Standard (`app/market_standard/`) and Assurance Portal (`app/assurance_portal/`) to PostgreSQL (`orm_models.py`, `pg_service.py`, Alembic `0013_market_standard_assurance.py` with RLS on Assurance tables, `tests/test_ms_and_assurance_pg.py`) and wired `trivyignores: .trivyignore` in `.github/workflows/security.yml`.
    - `5fea289` Added phantom `setuptools 70.3.0` entries (`CVE-2026-59890`, `GHSA-xmj3-9gf7-h52w`; image runs `setuptools-84.2.1`) to `.trivyignore` and `limit-severities-for-sarif: true` in `.github/workflows/security.yml`, turning **both** `Security Checks` and `Integration Tests` green on `main` (`0` Dependabot alerts).
    - `c177c52` Merged **PR #15** (`feature/db-business-logic-phase3`): pipeline runs tenant-independent stages only (Diff → Verifier), propagating real `confidence_score` into `RemediationAdapter`.
  - **PR #17 — Audit Remediation (`853c3c7`, merged into `main` & branch deleted):**
    - `7513509` F-01/F-03 (Assurance grant tenant match + `X-Assurance-Token` header), F-02 (`set_tenant_context()`), F-04 (rate-limiter logging + `RATE_LIMIT_FAIL_CLOSED`), F-05 (Unicode NFKC + zero-width/bidi stripping before PII redaction), F-07 (outermost `security_headers` middleware), F-11 (`validate_runtime_config()`).
    - `9fb89b7`–`2ca84eb` Migration `0014_extended_rls_policies`, `tenant_session()` helper, env-configurable DB pooling, startup `validate_runtime_config()`, F-06 NER-disabled warning, and RLS wiring across Assurance Portal, Obligation Graph, Atlas Intake, Audit Vault, `regulatory/pg_repositories.py`, and `team3_remediation/store.py`.
    - `818878c`–`4a615ab` `RedisRegulatoryLLMCache` with strict tenant-data bypass (F-09), Alert DLQ PostgreSQL persistence (`0015`, F-08), KYC case-file PostgreSQL persistence (`0016`, F-08), and Vendor RLS wiring.
    - `620ba03`–`e9f1beb` Live PostgreSQL CI fixes: `EXISTS` join RLS policy on `remediation_decisions` (no direct `tenant_id` column) and updated `tests/test_audit_vault.py` advisory-lock assertion to verify both `set_config` and `pg_advisory_xact_lock`.
  - **PR #18 — Approval Quorum Fix (`f9ed88d`, merged into `main` & branch deleted):**
    - `79d363a` Blocked the same reviewer name (`strip().casefold()`) from signing multiple roles on one plan revision (`team3_remediation/human_review.py`); updated `_decide()` helper in `team3_remediation/test_remediation.py`.
    - QA edge-case sweep caught a **reviewer-name normalization bypass** (see §6): double spaces (`"Alice  Smith"`), zero-width chars (`"Alice\u200bSmith"`), and fullwidth Unicode (`"\uff21lice Smith"`) bypass the exact `strip().casefold()` check.
  - **PR #19 — Transactional Review Decisions (`c2593c0`, merged into `main` & branch deleted):**
    - `42b631d` Added `record_human_decision_transactionally()` in `team3_remediation/store.py` using `SELECT ... FOR UPDATE` (preserving `set_tenant_context()` RLS enforcement), switched `POST /v1/compliance/remediate/{plan_id}/approve` in `team3_remediation/api.py`, and added regression test `test_transactional_decisions_preserve_previous_reviews`.
    - Prevents lost reviewer decisions under concurrent approvals; PostgreSQL concurrency stress testing and the PR #18 reviewer-name normalization bypass remain open (see §6).

---

## 3. Alembic Migration Chain

Single linear chain (verified unbroken):

1. `0001_initial_schema`
2. `0002_pipeline_runs_tenant_id`
3. `0002_api_key_auth`
4. `0003_api_key_scopes`
5. `0004_tenant_profile_map`
6. `0005_audit_vault_and_remediation_closure`
7. `0006_remediation_actions_and_evidence`
8. `0007_obligation_graph_and_fabric`
9. `0008_persistent_regulation_and_exports`
10. `0009_durable_background_jobs`
11. `0010_postgres_orchestration`
12. `0011_atlas_intake`
13. `0012_postgres_rls_policies` *(PostgreSQL only; safely no-ops on SQLite)*
14. `0013_market_standard_assurance` *(Market Standard & Assurance Portal tables + RLS)*
15. `0014_extended_rls_policies` *(RLS on pipeline, verification, remediation, reg profiles/assessments, export bundles)*
16. `0015_alert_dlq_persistence` *(durable `alert_delivery_records` + RLS)*
17. `0016_kyc_case_files` *(durable `kyc_case_files` + RLS)*

---

## 4. RBAC Scope Catalog (18 Domains)

All defined in `app/authorization.py` with `:read` and `:write` variants (unclassified routes fail closed with `403`):

`documents`, `ingestion`, `pipeline`, `diff`, `verification`, `remediation`, `orchestration`, `applicability`, `graph` *(covers `/v1/graph/*`, `/v1/fabric/*`, `/v1/atlas/*`)*, `prag`, `exports`, `kyc`, `vendor`, `market_standard`, `assurance`, `sovereign`, `connectors`, `shadow_run`.

Public exceptions in `app/auth_middleware.py`: `/health`, `/console` (static shell only), `/metrics` *(only when `METRICS_PUBLIC=true`)*, and OpenAPI docs *(only when `COMPLYR_ENV=development`)*.

---

## 5. Verified Test Matrix

**GitHub Actions CI on `main` (`c2593c0`):**
- `Integration Tests (PostgreSQL + Redis + Docker)` (`52888225296`): **`success`**
- `Security Checks` (`52888225298`): **`success`** (Bandit, Semgrep, `pip-audit`, Hadolint, Gitleaks, Trivy `container-scan`)
- Open PRs: **`0`** | Open Dependabot alerts: **`0`** | Source `TODO`/`FIXME` markers: **`0`**

**Latest Local Full-Component Sweep (`f9ed88d`):**
- Root + `team3_remediation` + `verifier_agent` (23 files): **`202 passed in 18.72s, 0 failed`**
- `Applicability-Agent/tests/`: **`65 passed in 8.99s, 0 failed`**
- `console-spa` production build (`vite v6.4.6`): **`success`** (`155.02 kB` JS / `50.05 kB` gzip in `3.31s`)
- Boundary probes: Market Standard (`k=9` suppressed / `k=10` published) **pass**; Assurance Portal (exact expiry blocked, 1s prior allowed, cross-tenant blocked) **pass**; **PR #18 reviewer-name normalization probe: `FAILED` (3 bypasses reproduced)**.

**Host Python (`Python 3.13.3`, SQLite/mocks):**
- Full host-compatible suite (`300` base + `4` production hardening + `3` cloud/observability + `6` enterprise additions + `6` AI evals/industry controls + `3` remaining spec depth): **`322 passed, 1 skipped, 0 failed`**
- Reliability hardening branch (`test_task1_model_separation.py`, `test_task2_pii_redaction.py`, `test_task3_e2e_pipeline.py`, `test_task4_llm_efficiency.py` + `test_verifier.py` + `test_prag.py` + `test_compliance_pipeline.py`): **`all green`** (`38 passed` on Tasks 1/3/4 + verifier; `29 passed` on Task 2 + PRAG/NER/alerts/evals; `29 passed` on Task 1 + verifier/pipeline)
- `Applicability-Agent/tests/`: **`65 passed, 0 failed`**
- Post-PR #14 verification (`test_atlas.py`, `test_production_hardening.py`, `test_cloud_and_observability.py`, `test_authorization.py`): **`83 passed, 19 skipped`** (`19` Postgres-only parametrized Atlas cases; `5` Atlas tests require Docker-only packages `openpyxl`, `fitz`, `celery`)
- Python syntax check (`py_compile`): **`75 files OK`**
- RBAC route-scope check (Phases 1–7 routers): **`38 mounted routes checked, 0 bad`**

**Docker-only test files (run via `.github/workflows/integration.yml` against `postgres:16-alpine` & `redis:7-alpine`):**
- `app/semantic_diff/test_engine.py`
- `tests/test_hitl.py`
- `tests/test_orchestration.py`
- `tests/test_regulatory_api.py`
- `tests/test_validation.py`
- `tests/test_durable_jobs.py`
- `tests/test_postgres_orchestration.py`
- `tests/test_atlas_live_worker.py`
- Full `tests/test_atlas.py` (`openpyxl`, `fitz`, `celery`, Postgres cases)

---

## 6. Remaining External Execution & Pilot-Readiness Checklist

All code-level audit remediations (`0014`–`0016`, RLS wiring, PR #15, PR #17, PR #18, PR #19), Dependabot (`0` alerts), and CI checks (`Security Checks` + `Integration Tests` green on `main` at `c2593c0`) are complete and removed from this checklist. What remains requires targeted hardening, live infrastructure, load testing, external credentials, or independent/legal sign-off before a real-data NBFC pilot:

- [ ] **Fix PR #18 reviewer-name normalization bypass & bind approvals to verified identities (Bug):** In `team3_remediation/human_review.py`, normalize `reviewer_name` with NFKC + invisible-char stripping + whitespace collapse (fixes double-space, zero-width `\u200b`, and fullwidth `\uff21` bypasses) and bind quorum decisions to verified OIDC/authenticated user IDs rather than free-text names.
- [ ] **Live scale & chaos testing (Step 6):** Run load, stress, spike, and soak tests (100 / 500 / 1,000 concurrent users across multiple tenants) against a staging Docker/Kubernetes stack with PgBouncer, `RATE_LIMIT_BACKEND=redis`, `LLM_CACHE_BACKEND=redis`, and S3 WORM storage; also run live `complyr_app` (non-owner) RLS verification and prompt-injection / PDF-bomb fuzz testing.
- [ ] **Live NVIDIA LLM verification & benchmarking:** run completion smoke test, latency, and token measurement with real `NVIDIA_API_KEY` against `nvidia/nemotron-3.5-lightning-30b-a3b` and `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`.
- [ ] **Benchmark Presidio NER accuracy (F-06):** evaluate `docker build --target ner` on Indian transliterated names, street addresses, and Devanagari PII.
- [ ] **DPDP retention & erasure policy (F-10):** formalize automated erasure vs statutory retention exceptions so raw PII never enters immutable audit vaults.
- [ ] **Provision AWS India infrastructure:** run `terraform init && terraform apply` inside `deploy/terraform/` (`ap-south-1` / `ap-south-2`), populate Secrets Manager/Vault, run `deploy/postgres/init-roles.sql`, and configure NIC/NPL NTP time sync + 6-hour CERT-In incident playbook.
- [ ] **Connect live IdP (OIDC + MFA):** configure Keycloak, Auth0, or Microsoft Entra ID and set `OIDC_ISSUER`, `OIDC_AUDIENCE`, and `JWKS_URL`.
- [ ] **Handle blocked opt-in feeds:** `6/8` live (`rbi_faqs`, `rbi_draft_directions`, `rbi_press_releases`, `pmla_fiu_ind`, `dpdp_meity`, `sebi_circulars`); `fatf_updates` and `mca_notifications` returned HTTP `403`.
- [ ] **Connect live sanctions & priority connectors:** ingest live OpenSanctions/UN/OFAC/UAPA deltas into `app/kyc/sanctions_feed.py` and implement wire-level OAuth/API clients for customer-selected connectors (§8.5).
- [ ] **Deploy live alerting & backup drills:** mount `/run/secrets/pagerduty_routing_key` and `/run/secrets/slack_webhook_url` for `deploy/observability/alertmanager.yml` and schedule `scripts/backup_and_verify.sh` + quarterly restore drills.
- [ ] **Independent assurance & legal review:** CERT-In empanelled VAPT/PDF fuzzing, SOC 2 Type II / ISO 27001 certification, and formal Indian compliance-counsel sign-off on all statutory thresholds (RBI, PMLA, DPDP Act 2023, CERT-In 180-day logs).

---

## 7. Known Environment Constraints & Notes

- Windows host Python 3.13.3 does not have `celery`, `psycopg`, `openpyxl`, `fitz` (PyMuPDF), `langgraph-checkpoint-sqlite`, `terraform`, `pip-compile`, or `pip-audit` installed; `docker`, `node`, and `npm` are installed.
- `app/prag/redactor.py` defaults to regex-only; Presidio NER is opt-in via `PRAG_NER_ENABLED=true` and `docker build --target ner`.
- Always respect git safety: **do not push to `origin` without explicit approval.**

---

## 8. Key Internal Commands

```bash
# Check working tree & recent commits
git status -s
git log -n 10 --oneline

# Run host-compatible enterprise & security suites
python -m pytest tests/test_enterprise_additions.py tests/test_ai_evals_and_industry_controls.py tests/test_remaining_spec_depth.py tests/test_production_hardening.py tests/test_cloud_and_observability.py tests/test_authorization.py -v
python -m pytest Applicability-Agent/tests/ -q

# Isolated PR #14 Atlas Docker acceptance
docker build -t complyr-atlas-complete-validation:local .
python tests/atlas_docker_acceptance.py

# Dependency locking & CVE audit (networked host / CI)
bash scripts/lock_deps.sh

# Backup & restore verification
bash scripts/backup_and_verify.sh

# Opt-in regulatory feed check (networked host)
python scripts/verify_feeds.py

# React Console SPA local dev
cd console-spa && npm install && npm run dev
```
