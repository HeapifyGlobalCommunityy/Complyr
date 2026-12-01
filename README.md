# Complyr — Compliance Operating System for Indian NBFCs

Complyr is a multi-agent backend platform that automates regulatory compliance for Indian NBFCs under RBI's Scale Based Regulation (SBR) — from ingesting RBI circulars and detecting semantic legal changes to assessing applicability, verifying citations, and generating auditable remediation plans.

The five original agent branches (PRs #1–#5) are merged into `main`. Together with the orchestration-owned Human Review and Audit capabilities, the platform now exposes all eight product-level agent roles through two LangGraph workflows.

---

## What's Done

### 1. Ingestion Agent — `app/` (merged & wired)
Live in `app/main.py` and `app/db.py` via Docker (FastAPI + Celery + Redis + PostgreSQL).
- Crawls RBI Notifications RSS, Notifications listing, NBFC Notifications, and Master Directions.
- Downloads PDFs, deduplicates via SHA-256 version hashes, extracts text with PyMuPDF, and falls back to Tesseract OCR for scanned pages.
- Indexes citable passages in PostgreSQL full-text search (`tsvector`), flags low-text pages (`< 80` chars) for review, tracks failures with retry/resolve endpoints, and supports manual PDF/CSV imports via `incoming/`.

### 2. Semantic Differentiator Agent — `app/semantic_diff/` (merged & wired)
Mounted at `/diff` in `app/main.py` with ORM tables registered in `app/db.py`.
- Compares any two `DocumentVersion` records using Nemotron-70B (NVIDIA API) with a deterministic heuristic fallback.
- Detects new obligations, prohibited actions, threshold changes, modality shifts, definition changes, relaxations/removals, and deadline changes.
- Aligns clauses across versions and stores each change with exact character offsets, page citations, confidence scores, and a `requires_human_review` flag.

### 3. Verifier Agent — `verifier_agent/` (merged, standalone)
- Enforces **grounded or silent** output via a two-layer pipeline: deterministic checks (superseded docs, quote matching, forbidden claims, cohort size, tenant scope, applicability) followed by LLM claim decomposition and entailment.
- Exposes FastAPI routes (`/v1/verify`, `/v1/verify/citations`, `/v1/verify/claims`) and protocol interfaces (`CorpusRepo`, `TenantGraphRepo`, `LLMClient`).

### 4. Remediation Agent — `team3_remediation/` (merged, standalone)
- Converts verified compliance gaps into policy/contract redlines, internal control specifications, Jira/ServiceNow tickets, QA test cases, and vendor attestation questionnaires.
- Enforces risk- and confidence-based human review routing (auto-approve `LOW`, Compliance Manager for `MEDIUM`, CRO + General Counsel + Head of Compliance quorum for `HIGH`/`CRITICAL`, blocked if confidence `< 0.80`) with SHA-256 audit hashes and HTML dossier export.

### 5. Applicability Agent — `Applicability-Agent/` (merged, standalone)
- Evaluates document-level and clause-level applicability against NBFC profiles (SBR layer, products, journeys, outsourcing) and maps applicable clauses to operational impact.
- Includes a standalone FastAPI + SQLite + Jinja2 web UI, seed data, PDF text extractor, and test suite.

### 6. Two-tier LangGraph orchestration — `orchestration/`

**Regulatory Intelligence Graph**

`Ingestion → Semantic Diff → Verifier → Verified Change Event`

**NBFC Assessment Graph**

`Applicability → Impact → Verifier → Remediation → Human Review → Audit`

- Runs every NBFC assessment in an isolated tenant-bound workflow.
- Uses SQLite checkpoints for durable pause/resume during human review.
- Provides deterministic conditional routing, idempotency, workflow status, event history, partial-failure dispatch, and authenticated approval contracts.
- Keeps remediation-plan approval separate from implementation and verified closure.
- Produces a SHA-256 audit manifest containing workflow history, approvals, and artifact references.
- Exposes orchestration routes under `/v1/orchestration` through the main FastAPI application.

### Agent coverage

| Product role | Implementation |
|---|---|
| Ingestion | Existing ingestion service, persisted-contract adapter |
| Semantic Diff | Existing semantic-diff service, persisted-contract adapter |
| Applicability | Existing agent, direct in-process adapter |
| Impact | Existing agent, direct in-process adapter |
| Verifier | Existing verifier plus deterministic orchestration contract |
| Remediation | Existing agent, direct in-process adapter |
| Human Review | Existing review component plus LangGraph interrupts |
| Audit | Local immutable evidence-manifest agent |

### Jev decision gates

Jev is optional and is used only for bounded routing decisions: regulatory evidence-versus-review triage, uncertain-applicability reviewer selection, and remediation review-tier selection. It never verifies citations, authorizes remediation, changes tenant scope, or marks work complete. Missing configuration, API errors, invalid choices, and low confidence all fall back conservatively to human review.

---

## What's Left

- **Verifier production adapters:** Implement `CorpusRepo`, `TenantGraphRepo`, and the configured independent verifier `LLMClient` against production stores. Until then, orchestration uses the deterministic verification contract and fails unsupported conclusions closed.
- **Database consolidation:** Move Applicability storage and orchestration metadata/checkpoints into the approved production database for multi-process deployment.
- **Evidence Vault integration:** Export the local Audit Agent manifest into the production evidence store and regulator-ready pack renderer.
- **Environment & secrets:** Configure `NVIDIA_API_KEY` in `.env` for Nemotron-70B semantic diffing.
- **Production hardening:** Replace the API's bearer-token integration boundary with the deployment identity provider, replace `create_all`/`ALTER TABLE` with Alembic migrations, move local PDF storage to S3-compatible object storage, and add structured logging, metrics, and alerting.

---

## Running Locally

```powershell
Copy-Item .env.example .env
docker compose up --build -d
```

Run the orchestration tests and offline demonstration:

```powershell
pytest -q tests/test_orchestration.py
python -m orchestration.demo
```

Optional Jev configuration:

```powershell
$env:TYPESAFE_API_KEY="<secret>"
$env:JEV_API_URL="https://api.typesafe.ai/v1/systemone"
$env:JEV_MODEL="jev-latest"
```

For production, pin `JEV_MODEL` to an approved model version. Without a key, the graphs remain fully runnable with conservative deterministic routing fallbacks.

- **Main API (Ingestion + Semantic Diff + Orchestration):** `http://localhost:8000/docs`
- **Applicability Agent UI (standalone):** `cd Applicability-Agent && uvicorn web.app:app --reload`
- **Manual PDF import (if RBI blocks automated fetch):**
  ```powershell
  docker compose exec worker python -m app.local_import `
    --source-url "https://rbidocs.rbi.org.in/..." `
    --title "Document title" /incoming/filename.pdf
  ```

---

## Stack

| Layer | Technology |
|-------|-----------|
| API | FastAPI + Uvicorn |
| Task queue | Celery + Redis |
| Database | PostgreSQL (SQLAlchemy 2.0) / SQLite (Applicability UI) |
| PDF & OCR | PyMuPDF + Tesseract |
| LLM | Nemotron-70B (NVIDIA API) |
| Orchestration | LangGraph + SQLite checkpoints |
| Decision gates | Jev (optional; deterministic fallback) |
| Infrastructure | Docker Compose |
