# Complyr RBI ingestion starter

A local starter for the first Complyr agent. It discovers RBI updates, downloads and preserves original PDFs, hashes each version, extracts text, runs OCR on sparse scanned pages, and indexes citable passages in PostgreSQL full-text search.

## What is included

- RBI Notifications RSS plus the RBI Notifications, Master Directions, and NBFC Notifications listing pages.
- PostgreSQL for document metadata, versions, failures, and searchable source passages.
- Local file storage for unchanged original PDFs (`data/regulatory-documents/`).
- FastAPI for health, crawl, document listing, search, and failed-ingestion endpoints.
- Celery worker and daily scheduler. Manual crawls are also available from the API.
- PyMuPDF for PDF text extraction; Tesseract OCR is used page-by-page when a page has little extractable text.

The initial Master Directions seed is focused on NBFC-specific directions. The general Notifications page and RSS feed may include material for other regulated entities; this starter stores RBI PDFs without deciding legal applicability. Applicability and semantic interpretation belong in downstream agents and human review.

## Prerequisites

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it.
2. Install [Visual Studio Code](https://code.visualstudio.com/).
3. Open this project folder in VS Code. The Docker extension is optional.

You do not need to install Python, PostgreSQL, Redis, or Tesseract on your computer; Docker runs them in containers. Original RBI PDFs are stored under the project's `data/regulatory-documents/` folder.

## Start it from VS Code

Open the VS Code terminal (**Terminal → New Terminal**, PowerShell on Windows) and run:

```powershell
Copy-Item .env.example .env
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
