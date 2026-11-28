# Complyr — Compliance Operating System for Indian NBFCs

Complyr is a multi-agent system that automates the full regulatory compliance lifecycle for Indian NBFCs under RBI's Scale Based Regulation (SBR) framework — from ingesting RBI circulars to generating executable remediation plans with human-in-the-loop governance.

---

## Architecture

```
RBI Website / RSS
      │
      ▼
┌─────────────────┐     ┌──────────────────────────┐
│ Ingestion Agent │────▶│ Semantic Differentiator   │
│  (✅ merged)    │     │ Agent  (🔄 PR #2 open)    │
│                 │     │                           │
│ Crawls, hashes, │     │ Detects legal changes     │
│ extracts, OCRs, │     │ between doc versions      │
│ indexes PDFs    │     │ (new obligations,         │
└─────────────────┘     │ threshold shifts, etc.)   │
                        └────────────┬──────────────┘
                                     │
                                     ▼
                        ┌──────────────────────────┐
                        │ Applicability Agent       │
                        │ (🔄 PR #5 open)           │
                        │                           │
                        │ Determines if a regulation│
                        │ applies to a given NBFC   │
                        │ profile (Base/Mid/Upper)  │
                        └────────────┬──────────────┘
                                     │
                                     ▼
                        ┌──────────────────────────┐
                        │ Verifier Agent            │
                        │ (🔄 PR #3 open)           │
                        │                           │
                        │ Grounds every claim in a  │
                        │ cited regulatory source.  │
                        │ Blocks unverified output. │
                        └────────────┬──────────────┘
                                     │
                                     ▼
                        ┌──────────────────────────┐
                        │ Remediation Agent         │
                        │ (🔄 PR #4 open)           │
                        │                           │
                        │ Generates policy redlines,│
                        │ control specs, Jira tickets│
                        │ QA cases, vendor forms,   │
                        │ and human approval flow   │
                        └──────────────────────────┘
```

---

## Status

| Agent | Status | PR | What it does |
|-------|--------|----|-------------|
| **Ingestion Agent** | ✅ Merged into `main` | #1 | Crawls RBI RSS + listing pages, downloads PDFs, hashes versions, runs OCR (Tesseract), indexes citable passages in Postgres full-text search |
| **Semantic Differentiator Agent** | 🔄 PR #2 — open | [#2](https://github.com/HeapifyGlobalCommunityy/Complyr/pull/2) | Compares two document versions, detects substantive legal changes using Nemotron-70B + heuristic fallback, stores per-clause diff items with citations |
| **Verifier Agent** | 🔄 PR #3 — open | [#3](https://github.com/HeapifyGlobalCommunityy/Complyr/pull/3) | Verifies every compliance claim has a valid cited source; deterministic checks + LLM claim entailment; blocks anything ungrounded |
| **Remediation Agent** | 🔄 PR #4 — open | [#4](https://github.com/HeapifyGlobalCommunityy/Complyr/pull/4) | Translates verified gaps into policy redlines, control specs, Jira tickets, QA test cases, vendor questionnaires; CRO/GC/HoC approval quorum for HIGH/CRITICAL risk |
| **Applicability Agent** | 🔄 PR #5 — open | [#5](https://github.com/HeapifyGlobalCommunityy/Complyr/pull/5) | Determines whether an RBI regulation applies to a specific NBFC (by layer, products, activity); clause-level evidence + confidence scores |

**Merge order:** #2 → #5 → #3 → #4

---

## What's running today (main branch)

The ingestion agent is fully operational via Docker.

### Quickstart

```powershell
Copy-Item .env.example .env
docker compose up --build -d
```

Open **http://localhost:8000/docs** for the Swagger UI.

### API endpoints (live)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Health check |
| POST | `/crawl` | Queue a crawl job (Celery) |
| GET | `/documents` | List ingested documents |
| GET | `/documents/{id}/versions` | All versions of a document |
| GET | `/documents/{id}/versions/{vid}/quality` | OCR quality signals per page |
| GET | `/quality-review` | Pages flagged for manual review |
| GET | `/search?q=...` | Full-text search across indexed passages |
| GET | `/failures` | Unresolved ingestion failures |
| POST | `/failures/{id}/retry` | Retry a failed ingestion |
| POST | `/failures/{id}/resolve` | Mark a failure resolved |

### RBI sources crawled

- RBI Notifications RSS feed
- RBI Notifications listing page
- RBI Master Directions (NBFC-focused)
- RBI NBFC Notifications listing page

### Manual PDF import

If RBI blocks automated download, save the PDF to `incoming/` and run:

```powershell
docker compose exec worker python -m app.local_import `
  --source-url "https://rbidocs.rbi.org.in/..." `
  --title "Document title" `
  /incoming/filename.pdf
```

For bulk import use `incoming/manifest.csv` (columns: `filename,source_url,title,publication_date`).

---

## What's left

| Item | Description |
|------|-------------|
| **Merge PRs #2–#5** | Review and merge the four open agent PRs in order |
| **Integration layer** | Wire all agents into a single `app/main.py` with shared router mounts and unified `db.py` table creation |
| **NVIDIA API key** | Add `NVIDIA_API_KEY` to `.env` for the Semantic Differentiator Agent (Nemotron model) |
| **CorpusRepo adapter** | Implement the `CorpusRepo` / `TenantGraphRepo` protocols in the Verifier Agent against the existing Postgres schema |
| **Auth & multi-tenancy** | Add authentication middleware and tenant isolation before any production use |
| **Postgres migrations** | Replace `ALTER TABLE IF NOT EXISTS` with Alembic for schema versioning |
| **S3 storage** | Replace local PDF storage with S3-compatible object storage for shared deployments |
| **Monitoring** | Add metrics, alerting, and structured logging across all agents |

---

## Stack

- **FastAPI** + **Celery** + **Redis** — API and async task queue
- **PostgreSQL** — document metadata, versions, text chunks, diff jobs
- **PyMuPDF** + **Tesseract** — PDF extraction and OCR
- **Nemotron-70B** (NVIDIA API) — legal semantic diff analysis
- **Docker Compose** — local orchestration
