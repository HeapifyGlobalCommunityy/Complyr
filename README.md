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


## Complyr — Remediation Agent & Human Review Gate


## 📁 Directory Structure
complyr/
└── team3_remediation/
    ├── schemas.py              # Pydantic V2 data contracts (all inputs & outputs)
    ├── remediation_agent.py    # Core AI engine — policy redlines, tickets, vendor Qs, HTML dossier
    ├── human_review.py         # Governance state machine, role routing & SHA-256 audit trail
    ├── workflow_graph.py       # State machine with feedback loops
    ├── api.py                  # FastAPI REST API
    ├── run_remediation.py      # CLI demo runner
    ├── interactive_review.py   # Interactive CLI for human review & sign-off
    ├── test_remediation.py     # Automated pytest test suite
    ├── batch_eval_runner.py    # Quality evaluator across all demo fixtures
    └── demo_data/
        ├── 01_digital_lending_kfs_leak.json         # RBI DLD 2022 — KFS APR & AWS data localization
        ├── 02_video_kyc_vcip_spoof.json             # RBI KYC Section 18 — V-CIP GPS spoofing
        └── 03_it_governance_disaster_recovery.json  # RBI IT Governance — DR in Singapore

        
## 🚀 Getting Started
1. Install dependencies
bash
pip install fastapi uvicorn pydantic python-docx pytest
2. Run the demo
bash
python team3_remediation/run_remediation.py

Generates:

remediation_plan_output.json — Full remediation plan
remediation_dossier.html — Visual HTML dossier
3. Run the REST API
bash
uvicorn team3_remediation.api:app --reload

Open Swagger UI: http://127.0.0.1:8000/docs

4. Run automated tests
bash
python -m pytest team3_remediation/test_remediation.py -v
5. Run batch quality evaluation
bash
python team3_remediation/batch_eval_runner.py


## 🔌 API Endpoints
Method	Endpoint	Description
POST	/v1/compliance/remediate	Generate a full remediation plan
POST	/v1/compliance/remediate/{plan_id}/approve	Submit a human review decision
GET	/v1/compliance/remediate/{plan_id}/dossier	Download the HTML dossier


## 🏛️ Governance Logic
Confidence Score	Risk Level	Required Approvers
≥ 0.85	HIGH / CRITICAL	CRO + General Counsel + Head of Compliance (+ CISO if data/cloud)
≥ 0.80	MEDIUM	Compliance Manager
< 0.80	Any	❌ Blocked — insufficient confidence
Any	LOW	✅ Auto-approved


## 🔐 Audit Trail

Every human decision is immutably logged with:

Field	Description
Who	Reviewer name & role
When	UTC timestamp
What	Decision + comments
Proof	SHA-256 cryptographic hash


## ✅ Test Results
5 passed, 0 failed in 0.88s
Test	What it covers
test_task_t23_policy_redlines_and_citations	Policy redlines & RBI citations
test_task_t24_tickets_and_test_cases	Jira tickets & QA test cases
test_task_t25_vendor_questionnaires	Vendor due diligence items
test_task_t26_risk_routing_high_vs_low	All 4 risk/confidence routing tiers
test_evidence_vault_hash_is_valid_sha256	SHA-256 audit hash integrity
