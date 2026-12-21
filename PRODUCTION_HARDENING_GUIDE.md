# Complyr — Cloud Production Hardening Guide (What & Why)

This document explains the **4 remaining Cloud Production Hardening items** from `README.md` so you can decide which ones to implement now, defer until cloud deployment, or skip for local/demo use.

---

## Quick Decision Summary

| # | Item | When Do You Actually Need It? | Effort | Local / Demo Needed? | Cloud / Live NBFC Needed? |
|---|---|---|---|---|---|
| 1 | **Dependency CVE Upgrades, Hash Pinning & Rate Limiting** | **Now** (CVEs) / **Before public exposure** (rate limiting) | Medium | CVEs: Yes (easy win) | **Mandatory** |
| 2 | **Cloud Storage (S3 WORM), Secrets Manager, DB Roles & Observability** | **Before cloud / production deployment** | High | No (keep local disk + `.env`) | **Mandatory** |
| 3 | **Live OIDC/IdP Wiring & Presidio NER Container Packaging** | **When onboarding real human users / free-text PII** | Medium | No (API keys + regex work now) | **Recommended** |
| 4 | **Live Postgres / Docker Integration CI** | **Before team scaling / production releases** | Low–Medium | No (365 host tests pass now) | **Strongly Recommended** |

---

## 1. Dependency CVE Upgrades, Hash Pinning & Rate Limiting

### What it is
- **Resolving Dependabot alerts (60 previously reported: 5 critical, 37 high, 18 moderate):** Upgrading vulnerable Python packages in `requirements.txt` (and transitive dependencies) to patched versions.
- **Hash pinning (`pip-compile --generate-hashes`):** Generating a lockfile where every package version includes a cryptographic SHA-256 hash so `pip install --require-hashes` rejects tampered or hijacked packages.
- **Redis-backed `slowapi` rate limiting:** Capping how many requests per minute/second a single API key or IP can send to endpoints like `POST /crawl`, `GET /search`, `POST /v1/prag/reason`, and `POST /v1/exports` — stored in Redis so limits apply across multiple API workers.

### Why it matters
- **Known CVEs are the easiest attack path:** Automated scanners actively exploit known vulnerabilities in older web/XML/PDF libraries. Five critical alerts mean production deployment would likely fail any bank or NBFC vendor security review immediately.
- **Supply-chain protection:** Hash pinning prevents dependency-confusion or compromised-mirror attacks during Docker builds.
- **Abuse & DoS prevention:** Without rate limiting, even an authenticated (or leaked) API key can trigger expensive crawls, OCR runs, or LLM calls and exhaust CPU, memory, or NVIDIA/OpenAI API budgets.

### Pros & Cons
- **Pros:** Low architectural risk; immediate security score jump; clears GitHub Security alerts; protects API costs.
- **Cons:** Major version bumps can occasionally cause breaking changes (mitigated by running the test suite); lockfiles require periodic regeneration.

### Recommendation
- **Do first (split if you prefer):** Upgrade CVEs and verify tests first; add `slowapi` rate limiting before exposing the API beyond `localhost`.

---

## 2. Cloud Storage (S3 Object Lock), Secrets Manager, DB Roles & Observability

### What it is
- **S3 Object Lock (WORM — Write Once, Read Many):** Moving raw regulatory PDFs and export bundles from local disk (`data/regulatory-documents/`) to AWS S3 (or S3-compatible storage in an **India region**, e.g. `ap-south-1` Mumbai / `ap-south-2` Hyderabad) with **Object Lock** enabled so files cannot be modified or deleted before a retention deadline.
- **AWS Secrets Manager / HashiCorp Vault:** Replacing `.env` files with a dedicated secrets manager that encrypts secrets at rest, controls access via IAM, and supports automatic rotation for `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `PRAG_REDACTION_SECRET`, and `NVIDIA_API_KEY`.
- **Separate DB roles (`complyr_migrator` vs `complyr_app`):** Running Alembic schema migrations with an admin role (`complyr_migrator`) while the running FastAPI/Celery services connect with a restricted role (`complyr_app`) that can only `SELECT`/`INSERT`/`UPDATE` (no `DROP TABLE`, `ALTER TABLE`, or schema changes).
- **Prometheus + Grafana alerting & 180-day CERT-In log retention in India:** Collecting metrics (API latency, error rates, crawl failures, queue depth, export counts), triggering alerts on anomalies, and shipping structured logs to India-resident immutable storage retained for at least **180 days**.

### Why it matters
- **Evidentiary integrity for regulators:** Local disk can be silently overwritten or lost when a container restarts. `app/storage.py` already prevents overwrites in code, but S3 Object Lock enforces immutability at the *infrastructure* level — critical when proving to RBI auditors that a circular or evidence pack wasn't tampered with.
- **Zero-trust blast-radius reduction:** If the API container is compromised, a least-privilege `complyr_app` DB role prevents attackers from wiping schema or audit tables, and Secrets Manager avoids plaintext secrets sitting on disk or in container env dumps.
- **India regulatory expectations:**
  - **CERT-In Directions (2022):** Requires ICT system logs to be maintained securely for a rolling period of **180 days** within Indian jurisdiction *(verify exact applicability and incident-reporting timelines with compliance counsel)*.
  - **RBI IT / Data Localization & DPDP Act 2023:** Financial and customer-linked logs/backups generally need India-resident storage and strong access controls *(verify scope with compliance counsel)*.

### Pros & Cons
- **Pros:** Enterprise-grade resilience, audit defensibility, and multi-replica horizontal scaling (shared S3 instead of local disk).
- **Cons:** Introduces cloud costs (S3, Secrets Manager, monitoring stack) and requires AWS/cloud credentials; overkill if you are only running a local prototype.

### Recommendation
- **Defer until cloud deployment**, except separating `complyr_migrator` vs `complyr_app` DB roles (which can be done cheaply in `docker-compose.yml` whenever you want).

---

## 3. Live OIDC/IdP Wiring & Presidio NER Container Packaging

### What it is
- **Live OIDC/IdP wiring (`app/oidc_auth.py`):** Right now, `app/oidc_auth.py` contains the MFA claim checks (`amr`/`acr`) and role-to-scope mapping logic, while live API requests use tenant API keys (`Authorization: Bearer <key>`). Wiring it to a real identity provider (**Keycloak**, **Auth0**, or **Microsoft Entra ID**) fetches signing keys from the IdP's **JWKS** endpoint, verifies JWT signatures/expiry/issuer/audience, and lets human compliance officers log into `/console` with SSO + MFA.
- **Optional Presidio NER container target:** Right now, `app/prag/ner.py` supports Microsoft Presidio lazily via `requirements-ner.txt`, disabled by default (`PRAG_NER_ENABLED=false`). Packaging an optional multi-stage Docker build target (e.g. `docker build --target ner`) pre-installs `presidio-analyzer`, `spacy`, and the English language model weights so containers don't download gigabytes at runtime.

### Why it matters
- **Human accountability & offboarding:** API keys are great for backend/SDK automation, but humans shouldn't paste long-lived keys into browsers forever. OIDC/SSO with MFA ties every approval to a named employee and instantly revokes access when they leave the NBFC.
- **Stronger PII redaction on messy free text:** Regex catches structured Indian identifiers (`PAN`, `AADHAAR`, `IFSC`, `UPI`, `PHONE`, `EMAIL`, bank accounts), but **Presidio NER** catches unstructured **person names, street addresses, and organization names** inside free-text notes, tickets, or policy drafts before anything reaches an LLM.

### Pros & Cons
- **Pros:** Ready for real enterprise SSO/MFA; stronger DPDP privacy posture for unstructured text.
- **Cons:**
  - OIDC requires running or paying for an IdP (Keycloak/Auth0/Entra) and managing redirect URIs/roles.
  - Presidio + spaCy adds **~500 MB–1 GB** to the container image and increases RAM usage/latency on CPU.

### Recommendation
- **Build the optional Docker target for Presidio** if you expect unstructured customer text soon; **wire live OIDC** when you have an actual IdP tenant (Keycloak local container, Auth0, or Entra ID) to connect to.

---

## 4. Live Postgres / Docker Integration CI

### What it is
Running the **5 test files** that currently cannot run on your Windows host Python (because `celery`, `psycopg`, and `langgraph-checkpoint-sqlite` are installed in Docker, not on host):
1. `app/semantic_diff/test_engine.py`
2. `tests/test_hitl.py`
3. `tests/test_orchestration.py`
4. `tests/test_regulatory_api.py`
5. `tests/test_validation.py`

In GitHub Actions, this adds a CI job with `postgres:16` and `redis:7` service containers that runs `alembic upgrade head` followed by `pytest` on **100% of the repository's tests** on every PR/push.

### Why it matters
- **Catches real database bugs that SQLite hides:** Host tests use SQLite stubs (`JSON` instead of PostgreSQL `JSONB`, no real `tsvector` full-text search, no real Alembic execution against Postgres). A broken migration or Postgres-only SQL query can pass all 365 host tests and still crash in Docker.
- **Verifies full multi-agent & HITL wiring:** Confirms `celery`, `psycopg`, and LangGraph checkpointing actually work together end-to-end on every code change.

### Pros & Cons
- **Pros:** Highest confidence-to-effort ratio; free on public/standard GitHub Actions minutes; catches regressions before merge.
- **Cons:** Adds ~2–4 minutes to CI runtime.

### Recommendation
- **Do early** — it is low-effort, free, and immediately eliminates the blind spot between host SQLite tests and real PostgreSQL + Redis + Celery.

---

## Suggested Implementation Order (If You Decide to Proceed)

1. **Item 4 (Live Postgres / Docker Integration CI)** — lowest risk, immediately validates everything already built.
2. **Item 1 (Dependency CVE upgrades + hash pinning + `slowapi` rate limiting)** — highest immediate security impact.
3. **Item 3 (Optional Presidio Docker target + live OIDC/JWKS wiring)** — when onboarding human users or unstructured text.
4. **Item 2 (S3 Object Lock, Secrets Manager, DB roles, Prometheus/Grafana & 180-day logs)** — when deploying to AWS / India cloud.

> **Legal/Compliance Note:** Regulatory references (CERT-In 180-day log retention, DPDP Act 2023, RBI IT governance/data localization) are engineering guidance only — *verify exact applicability and statutory requirements with compliance counsel.*
