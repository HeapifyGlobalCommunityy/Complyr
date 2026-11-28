# Complyr: Team 3 - Remediation Agent & Human Review Gate

Welcome to **Team 3** of the Complyr Engineering & Product Cohort.

## Team 3 Responsibilities
- **Verifier Agent**: Checks every conclusion against exact source text spans and rejects ungrounded claims (Dual-Rail verification).
- **Remediation Agent (Your Focus)**: Turns abstract regulatory gaps into concrete, actionable operational fixes (policy redlines, Jira tickets, control specs, test cases, vendor questionnaires).
- **Human Review Agent**: Routes high-risk decisions and remediation plans to named human approvers (CRO, CISO, GC, Head of Compliance) before any action is executed.

## Directory Structure
```
complyr/
└── team3_remediation/
    ├── __init__.py           # Package exports
    ├── schemas.py            # Pydantic v2 data contracts (Inputs & Outputs)
    ├── remediation_agent.py  # Core Remediation Engine
    ├── human_review.py       # Governance state machine & audit hash generator
    └── example_run.py        # End-to-end runnable simulation
```

## Running the Simulation
```bash
python team3_remediation/example_run.py
```
# Complyr: Regulatory Ingestion and Semantic Differentiation

A local development implementation of regulatory ingestion and semantic change analysis for Complyr. It discovers RBI updates, downloads and preserves original PDFs, hashes each version, extracts text, runs OCR on sparse scanned pages, and indexes citable passages in PostgreSQL full-text search.
# Complyr — Compliance Operating System for Indian NBFCs

Complyr is a multi-agent system that automates the full regulatory compliance lifecycle for Indian NBFCs under RBI's Scale Based Regulation (SBR) framework — from ingesting RBI circulars to generating executable remediation plans with human-in-the-loop governance.

---

## Architecture

The initial Master Directions seed is focused on NBFC-specific directions. The general Notifications page and RSS feed may include material for other regulated entities; this starter stores RBI PDFs without deciding legal applicability. The semantic diff component compares selected provisions and produces cited candidate changes. Customer applicability, operational impact, remediation, and final verification belong to separate agents and human review.

## Prerequisites

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it.
2. Install [Visual Studio Code](https://code.visualstudio.com/).
3. Open this project folder in VS Code. The Docker extension is optional.

You do not need to install Python, PostgreSQL, Redis, or Tesseract on your computer; Docker runs them in containers. Original RBI PDFs are stored under the project's `data/regulatory-documents/` folder.

## Start it from VS Code

Open the VS Code terminal (**Terminal → New Terminal**, PowerShell on Windows) and run:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up --build -d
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

The importer reads every row in the manifest from files inside `incoming/` and reports each result. It is separate from RBI crawling and does not use `MAX_DOCUMENTS_PER_RUN`; the crawl limit continues to constrain automated discovery. Already imported files are marked unchanged, and a failure on one row does not prevent the remaining rows from being processed.


## Semantic Differentiator Agent

The implementation is in `app/semantic_diff/`. It consumes ingested document versions and returns candidate changes with previous and updated source evidence. It does not determine customer applicability or prescribe remediation.

### Configuration

Set these values in `.env` when using NVIDIA-hosted model analysis:

```dotenv
NVIDIA_API_KEY=<your-key>
NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
NEMOTRON_MODEL=nvidia/llama-3.1-nemotron-70b-instruct
```

Never commit `.env`. Restart the API after changing environment variables. With no usable API key, analysis uses a limited deterministic fallback. Each model request has a 90-second timeout and at most one retry. Full comparisons can take several minutes because clauses are processed sequentially.

### Database compatibility

New installations create `clause_reference` and `title` as PostgreSQL `TEXT`. SQLAlchemy `create_all()` does not widen columns in existing databases. Apply the idempotent migration once when upgrading an older installation:

```powershell
docker compose exec -T api python -m app.semantic_diff.migrate
```

The migration changes only those two semantic diff columns and preserves existing rows. Previous job results are historical outputs; code changes do not repair them automatically.

### Select comparable sources

Use `GET /documents` and `GET /documents/{document_id}/versions` to identify source titles, hashes, publication dates, and version IDs. IDs reflect ingestion order and do not establish regulatory chronology.

For two versions of the same stored document:

```powershell
$baseVersion = 1  # Replace with the earlier version ID
$newVersion = 2   # Replace with the later version ID
$uri = "http://localhost:8000/diff/compare?base_version_id=$baseVersion&new_version_id=$newVersion"
$result = Invoke-RestMethod -Method Post -Uri $uri -TimeoutSec 1800
$result
```

Different document records require explicit page ranges for both sources. This also applies when two editions were imported under different URLs. Compare provisions covering the same subject; a narrow circular and an entire consolidated direction are not equivalent scopes.

For the local DLG sources, version 5 is a six-page circular and version 4 is a 54-page Credit Facilities direction. The following is a partial comparison of the old circular with the newer DLG section and adjacent general provisions. Page 28 includes broader material, so reviewers must check scope before interpreting additions:

```powershell
$uri = 'http://localhost:8000/diff/compare?base_version_id=5&new_version_id=4&base_page_start=1&base_page_end=6&new_page_start=23&new_page_end=28'
$result = Invoke-RestMethod -Method Post -Uri $uri -TimeoutSec 1800
$job = Invoke-RestMethod "http://localhost:8000/diff/jobs/$($result.job_id)"
$job | Select-Object job_id, status, review_reason, total_changes_detected
$job.changes | Select-Object change_category, title, confidence_score, requires_human_review
$job | ConvertTo-Json -Depth 20 | Set-Content -Encoding utf8 data/diff-review.json
```

Page ranges are inclusive and use PDF page numbers, starting at one. Each selected range must contain indexed source chunks. A scoped comparison makes no claim about material outside those ranges. Missing versions return HTTP 404; invalid versions, chronology, or ranges return HTTP 422.

### Output and review contract

- `POST /diff/compare` runs synchronously and returns the saved job ID and status.
- `GET /diff/jobs` lists recent jobs.
- `GET /diff/jobs/{job_id}` returns findings, evidence, offsets, pages, and review reasons.
- `COMPLETED` means processing finished without recorded review conditions; it is not a compliance certification.
- `REVIEW_REQUIRED` indicates model-generated candidates, approximate alignment, unmatched provisions, partial scope, or fallback analysis.
- `FAILED` means processing could not finish. The job records the failure reason.

Supported output categories are new obligations, prohibitions, thresholds, modality, definitions, relaxation or removal, deadlines, and reporting requirements. Model coverage depends on the source and response quality. The fallback handles only a subset and must not be treated as an exhaustive detector.

Confidence is an uncalibrated ranking signal, not a probability of legal correctness. Original model scores are retained in `details.model_confidence`. Model candidates are capped at 0.85, heuristic candidates at 0.75, and uncertain alignment at 0.65. Model and heuristic candidates require human review. Filtering only by a high score is not a valid quality check.

Citations use zero-based character offsets with an exclusive end into the stored `normalized_text`. The full quote is checked after known formatting-line removal, and offsets map back to the original stored text. Page numbers come from ingestion chunks. Prefix/suffix similarity alone is not accepted. Matching a quotation proves its presence in the source; it does not prove the model's interpretation or the absence of an older equivalent obligation.

### Validation

Run the offline regression suite with the application dependencies installed:

```powershell
docker compose exec -T api python -m unittest app.semantic_diff.test_engine -v
```

Without a local PostgreSQL driver, the same tests can use SQLite for module initialization. Database interactions and model calls in this suite are mocked:

```powershell
$env:DATABASE_URL = 'sqlite://'
python -m unittest app.semantic_diff.test_engine -v
Remove-Item Env:DATABASE_URL
```

Tests cover source mapping, invented citations, output validation, scope guards, renumbering, modality equivalence, fallback behavior, and persistence orchestration. They do not establish legal accuracy or replace a labelled evaluation corpus.

### Known limitations and troubleshooting

Clause alignment is conservative and one-to-one. Split, merged, deleted, and heavily rewritten provisions require review; unmatched text is not proof of a new or removed obligation. The current schema requires updated-version evidence, so pure deletions are flagged at job level rather than emitted with fabricated updated citations. Page ranges can include unrelated provisions, and page boundary clauses may be incomplete.

Comparison requests are synchronous. A client timeout or `curl: (52) Empty reply from server` does not establish whether a job completed. Check `/diff/jobs` and `docker compose logs --tail 100 api` before retrying. The development API uses `--reload`; editing Python files during a comparison can restart the process and interrupt it. A durable background comparison queue and cancellation are not implemented.

For a column-length error, run the migration above. For a citation failure, inspect the source extraction and quote rather than weakening validation. For excessive additions, verify source scope and alignment before adjusting the model prompt or confidence threshold.
- **FastAPI** + **Celery** + **Redis** — API and async task queue
- **PostgreSQL** — document metadata, versions, text chunks, diff jobs
- **PyMuPDF** + **Tesseract** — PDF extraction and OCR
- **Nemotron-70B** (NVIDIA API) — legal semantic diff analysis
- **Docker Compose** — local orchestration
