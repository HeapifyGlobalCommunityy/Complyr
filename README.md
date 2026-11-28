# Complyr — Compliance Operating System for Indian NBFCs

Complyr is a multi-agent backend platform that automates regulatory compliance for Indian NBFCs under RBI's Scale Based Regulation (SBR) — from ingesting RBI circulars and detecting semantic legal changes to assessing applicability, verifying citations, and generating auditable remediation plans.

All five agent branches (PRs #1–#5) are merged into `main`.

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

---

## What's Left

- **Unified API & DB integration:** Mount `verifier_agent` and `team3_remediation` routers into `app/main.py` (currently only Ingestion and Semantic Diff are mounted), and either migrate `Applicability-Agent` from SQLite into PostgreSQL or wire it as a sidecar service.
- **Verifier repository adapters:** Implement `CorpusRepo` and `TenantGraphRepo` against the main PostgreSQL tables (`documents`, `document_versions`, `text_chunks`).
- **End-to-end pipeline orchestration:** Chain the agents automatically (`Ingestion` → `Semantic Diff` → `Applicability` → `Verifier` → `Remediation`).
- **Environment & secrets:** Configure `NVIDIA_API_KEY` in `.env` for Nemotron-70B semantic diffing.
- **Production hardening:** Add authentication and tenant-isolation middleware, replace `create_all`/`ALTER TABLE` with Alembic migrations, move local PDF storage to S3-compatible object storage, and add structured logging, metrics, and alerting.

---

## Running Locally

```powershell
Copy-Item .env.example .env
docker compose up --build -d
```

- **Main API (Ingestion + Semantic Diff):** `http://localhost:8000/docs`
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
| Infrastructure | Docker Compose |
