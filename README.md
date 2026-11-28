# Complyr — Compliance Operating System for Indian NBFCs

Complyr is a multi-agent backend system built to automate regulatory compliance for Indian NBFCs under RBI's Scale Based Regulation (SBR). It watches for RBI circulars, extracts and versions them, detects what changed legally, determines who is affected, verifies every claim against a cited source, and produces executable remediation plans with an auditable human-approval workflow.

---

## What's Done

### Ingestion Agent — `app/` (merged, running)

The core pipeline is live. On a schedule (or manual trigger), the agent:

- Crawls four RBI sources: the notifications RSS feed, the notifications listing page, Master Directions, and NBFC Notifications
- Downloads each regulatory PDF, computes a SHA-256 hash, and skips unchanged versions
- Extracts text with PyMuPDF; falls back to Tesseract OCR page-by-page for scanned pages
- Stores documents, versioned hashes, and full OCR quality signals in PostgreSQL
- Indexes citable passages in full-text search (`tsvector`) for citation-ready retrieval
- Flags pages with fewer than 80 characters for manual review
- Tracks ingestion failures with retry and resolve endpoints
- Supports manual PDF import via `incoming/` folder or a CSV manifest

Everything runs in Docker (FastAPI + Celery + Redis + PostgreSQL). The API is documented at `/docs`.

### Semantic Differentiator Agent — `app/semantic_diff/` (PR #2, open)

Built and tested; waiting for review and merge.

- Compares any two stored `DocumentVersion` IDs and identifies substantive legal changes at the clause level
- Uses Nemotron-70B (via NVIDIA API) for deep legal semantic analysis; falls back to a deterministic heuristic diff when the model is unavailable or returns noise
- Detects seven change categories: new obligations, prohibited actions, threshold changes, modality shifts (discretionary → mandatory), definition changes, relaxations/removals, and deadline changes
- Aligns clauses between versions using exact match, heading match, and approximate sequence matching; flags uncertain alignments for human review
- Stores every change item with precise character offsets, page citations, confidence scores, and a `requires_human_review` flag
- 33-test regression suite included

---

## What's Left

### Verifier Agent — `verifier_agent/` (PR #3, open)

Built and tested; orphan branch rebased onto main; waiting for review.

- Accepts any compliance claim (answer, explanation, evidence) alongside its citations and runs a two-layer check
- Layer 1 (deterministic, no LLM): checks for superseded documents, quote mismatches, forbidden claims, market practice cohort size, tenant entity scope, and clause applicability to NBFC profile
- Layer 2 (LLM): decomposes the claim into atomic sub-claims, then entails each against the cited clause text
- Returns a structured `VerificationResult` with verdict (`verified / partially_verified / needs_human / failed`), confidence score, and per-claim support status
- Nothing passes unless every regulatory claim has a verified citation — grounded or silent

**Integration needed:** implement `CorpusRepo` and `TenantGraphRepo` protocols against the existing PostgreSQL schema from the ingestion agent.

### Remediation Agent — `team3_remediation/` (PR #4, open)

Built and tested; waiting for review.

- Accepts a verified compliance gap (impact assessment) and generates a full remediation plan
- Produces four artifact types: policy/contract redlines with proposed clause text and RBI citations, internal control specifications (PREVENTIVE/DETECTIVE/CORRECTIVE), engineering tickets ready for Jira/ServiceNow dispatch, and compliance QA test cases
- Generates vendor attestation questionnaires for LSP/third-party due diligence
- Routes plans through a risk-aware human approval workflow: LOW risk auto-approved, MEDIUM needs Compliance Manager sign-off, HIGH/CRITICAL needs CRO + General Counsel + Head of Compliance quorum
- Confidence < 0.80 blocks approval entirely regardless of risk level
- Every decision is immutably logged with reviewer, role, UTC timestamp, and SHA-256 audit hash
- Exports a visual HTML dossier with color-coded redlines for the approver

**Integration needed:** connect `ImpactAssessmentInput` to the Verifier Agent's output; wire router into main FastAPI app.

### Applicability Agent — `Applicability-Agent/` (PR #5, open)

Built and tested; waiting for review.

- Determines whether an RBI regulation (or specific clause) applies to a given NBFC based on its SBR layer (Base/Middle/Upper), registered products, active journeys, and outsourcing status
- Evaluates document-level scope criteria first, then clause-level applicability criteria with clause-by-clause evidence and confidence scores
- Flags draft/consultation papers and missing profile fields for human review before making any determination
- Runs a full pipeline through an Impact Agent that maps applicable clauses to specific products and customer journeys
- Standalone FastAPI + SQLite app with a Jinja2 web UI, seed data for 15 NBFC profiles and common RBI regulations, and 6 test files

**Integration needed:** expose as a sidecar or integrate its decision engine into the main Postgres-backed stack; link output into the Semantic Differentiator → Verifier → Remediation pipeline.

### Integration layer (not started)

Once all PRs are merged:

- Mount all agent routers in `app/main.py`
- Update `app/db.py` to register semantic diff ORM models and auto-create their tables on startup
- Add `NVIDIA_API_KEY`, `NVIDIA_BASE_URL`, `NEMOTRON_MODEL` to `.env`
- Implement `CorpusRepo`/`TenantGraphRepo` adapters for the Verifier Agent
- Replace `ALTER TABLE IF NOT EXISTS` with Alembic migrations
- Add authentication and tenant isolation middleware
- Replace local PDF storage with S3-compatible object storage
- Add structured logging, metrics, and alerting

---

## Running locally

```powershell
Copy-Item .env.example .env
docker compose up --build -d
```

API docs: **http://localhost:8000/docs**

Manual PDF import (when RBI blocks automated download):

```powershell
docker compose exec worker python -m app.local_import `
  --source-url "https://rbidocs.rbi.org.in/..." `
  --title "Document title" /incoming/filename.pdf
```

---

## Stack

| Layer | Technology |
|-------|-----------|
| API | FastAPI 0.115 |
| Task queue | Celery 5.5 + Redis |
| Database | PostgreSQL (SQLAlchemy 2.0) |
| PDF extraction | PyMuPDF + Tesseract OCR |
| LLM (semantic diff) | Nemotron-70B via NVIDIA API |
| Infrastructure | Docker Compose |
