# Complyr: Regulatory Ingestion and Semantic Differentiation

A local development implementation of regulatory ingestion and semantic change analysis for Complyr. It discovers RBI updates, downloads and preserves original PDFs, hashes each version, extracts text, runs OCR on sparse scanned pages, and indexes citable passages in PostgreSQL full-text search.

## What is included

- RBI Notifications RSS plus the RBI Notifications, Master Directions, and NBFC Notifications listing pages.
- PostgreSQL for document metadata, versions, failures, and searchable source passages.
- Local file storage for unchanged original PDFs (`data/regulatory-documents/`).
- FastAPI for health, crawl, document listing, search, and failed-ingestion endpoints.
- Celery worker and daily scheduler. Manual crawls are also available from the API.
- PyMuPDF for PDF text extraction; Tesseract OCR is used page-by-page when a page has little extractable text.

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

The first build downloads the runtime images and Python packages, so it can take a few minutes. Check that the services started:

```powershell
docker compose ps
```

Open the API page at <http://localhost:8000/docs>. The database schema is created automatically when the API starts.

## Run the first crawl

In the API page, open **POST /crawl**, select **Try it out**, then **Execute**. This queues an ingestion job. Follow its progress in the VS Code terminal:

```powershell
docker compose logs -f worker
```

The scheduled crawler also runs daily at 2:00 AM India time. The first crawl can take a while because it downloads PDFs and extracts them. If RBI's RSS feed is temporarily unavailable, the listing pages are still attempted.

## View what was ingested

- **GET /documents** lists indexed documents and their latest stored versions.
- **GET /documents/{document_id}/versions** lists every stored version for a document, newest first.
- **GET /documents/{document_id}/versions/{version_id}/quality** shows page character counts, whether OCR ran, and pages with fewer than 80 extracted characters.
- **GET /quality-review** lists pages flagged for manual review.
- **GET /search?q=know+your+customer** searches extracted passages. Results include the RBI URL, page, section heading, version hash, and character offsets for citation.
- **GET /failures** shows unresolved download or extraction failures, including IDs for actions. **POST /failures/{failure_id}/retry** queues a retry; **POST /failures/{failure_id}/resolve** marks a reviewed failure resolved.

Low-text flags are review hints, not OCR accuracy scores. New PDF versions get page signals during ingestion. To add signals to existing versions, run `docker compose exec worker python -m app.quality_backfill`.

Stop the services while keeping the downloaded corpus:

```powershell
docker compose down
```

Start them again with `docker compose up -d`. The Postgres data is in a Docker volume and survives a normal stop. PDFs stay in the project `data/` folder.

## Useful commands

```powershell
docker compose logs -f api       # API logs
docker compose logs -f worker    # crawl and OCR logs
docker compose restart worker    # restart the ingestion worker
```

## Before using beyond local development

This is a starter, not a production deployment. Add authentication and authorization to the API, database migrations, stronger OCR confidence checks and review workflow, fetch caching/conditional requests, metrics and alerting, and deployment secrets management. Replace local document storage with S3-compatible object storage for shared or production deployments. Review RBI website terms and crawl politely. Keep original PDFs immutable; do not treat extracted/OCR text as authoritative without checking the cited source page.

## Import a PDF downloaded manually

If RBI returns a human-verification page to the automated downloader but the PDF opens in your browser, save that PDF into the project `incoming/` folder. The worker container mounts this folder read-only. Import one file with:

```powershell
docker compose exec worker python -m app.local_import `
  --source-url "https://rbidocs.rbi.org.in/rdocs/content/pdfs/Utkarsh202910042026.pdf" `
  --title "Utkarsh document" `
  /incoming/Utkarsh202910042026.pdf
```

The import reads the local file only; it does not make another request to RBI. It stores the original, hashes it, extracts/OCRs it, creates the version record, and indexes citation-ready passages. Replace the URL and title with those for the PDF you downloaded. Re-importing the same file and URL reports `unchanged` instead of duplicating the version.

For several files, create `incoming/manifest.csv` with columns `filename,source_url,title,publication_date` (the date column is optional), then run:

```powershell
docker compose exec worker python -m app.local_import --manifest /incoming/manifest.csv
```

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
