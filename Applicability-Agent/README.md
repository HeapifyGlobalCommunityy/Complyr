# COMPLYR — The Compliance Operating System for Indian NBFCs
## Regulatory Applicability Assessment System (FastAPI Backend)

[![FastAPI](https://img.shields.io/badge/FastAPI-0.165.0-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Uvicorn](https://img.shields.io/badge/ASGI-Uvicorn-20B2AA.svg)](https://www.uvicorn.org)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![OpenAPI / Swagger](https://img.shields.io/badge/docs-OpenAPI%20%2F%20Swagger-green.svg)](http://127.0.0.1:5000/docs)
[![Database](https://img.shields.io/badge/database-SQLite%20relational-emerald.svg)](#3-database-architecture--data-model)
[![Regulator](https://img.shields.io/badge/regulator-RBI%20Scale--Based-orange.svg)](#)

**Complyr** is an enterprise regulatory compliance operating system designed specifically for Indian **Non-Banking Financial Companies (NBFCs)** regulated by the Reserve Bank of India (RBI).

The entire backend is built with high-performance **FastAPI**, serving both dynamic interactive SSR compliance workflows (via Jinja2 templates) and automated programmatic **REST APIs** with comprehensive **Pydantic v2 validation**, auto-generated interactive **Swagger UI (`/docs`)**, and **ReDoc (`/redoc`)**.

This release delivers the complete **Regulatory Applicability Assessment System** — answering the critical compliance question:
> *"Does a particular RBI regulation or regulatory change apply to this particular NBFC?"*

The system features persistent SQLite storage, company profile versioning, pure-Python PDF document ingestion, deterministic clause-by-clause rule matching, zero-hallucination evidentiary grounding, human review governance sign-offs, and an automated ingestion API.

---

## 1. System Capabilities & Core Modules

```
┌────────────────────────────────────────────────────────────────────────┐
│             COMPLYR REGULATORY APPLICABILITY SYSTEM WORKFLOW           │
├────────────────────────────────────────────────────────────────────────┤
│                                                                        │
│  1. Company Onboarding & Profiles (Persistent SQLite, Versioned)      │
│              ↓                                                         │
│  2. Regulatory Ingestion (PDF Manual Upload, Text Input, REST API)     │
│              ↓                                                         │
│  3. Clause Segmentation & Text Analysis (Obligations, Criteria, Excs) │
│              ↓                                                         │
│  4. Deterministic Decision Engine (APPLICABLE / NOT / REVIEW)          │
│              ↓                                                         │
│  5. Evidentiary Audit Dossier (Verbatim Quotes, Page Citations)        │
│              ↓                                                         │
│  6. Human Review Queue & Governance Sign-Off (CCO Attestation)         │
│              ↓                                                         │
│  7. Version Tracking & Side-by-Side Assessment Comparison              │
│                                                                        │
└────────────────────────────────────────────────────────────────────────┘
```

### Key Modules:

1. **Company Profile Management (`/profiles`)**
   - Persistent relational storage for multi-entity NBFC profiles.
   - Comprehensive profile attributes: SBR Layer (`NBFC-BL`, `NBFC-ML`, `NBFC-UL`, `NBFC-TL`), deposit-taking status (`NBFC-D` vs `NBFC-ND`), asset size (₹ Crores), product lines, digital lending activities, LSP usage, customer segments, geographies, and business activities.
   - **Immutable Version Tracking:** Editing a company profile increments its version counter and archives an immutable snapshot in `company_history`. Past assessments stay bound to the exact profile version at the time of evaluation.

2. **Regulatory Document Management (`/regulations`)**
   - Clear distinction between **DEMO MODE** (clearly labelled synthetic test scenarios) and **LIVE DOCUMENT MODE** (official RBI circulars).
   - **Manual PDF Upload:** Built-in pure-Python PDF stream extractor (`compli_core/utils/pdf_extractor.py`) parses text streams, detects unreadable scanned image PDFs with clean warnings, and automatically segments text into discrete numbered clauses with criteria, obligations, and exceptions.
   - **Structured Text Input:** Allows direct paste of regulatory notices.
   - **Clause Inspector (`/regulations/<id>`):** Interactive inspection of individual clauses, headings, page numbers, and condition criteria.

3. **Deterministic Applicability Decision Engine (`compli_core/decision_engine/engine.py`)**
   - Strictly evaluates 9 factual dimensions:
     1. NBFC SBR Layer (`Base`, `Middle`, `Upper`, `Top`)
     2. Deposit status (`Deposit-Taking` vs `Non-Deposit Taking`)
     3. Asset size thresholds (e.g. ₹500 Cr, ₹1,000 Cr, ₹10,000 Cr)
     4. Product lines (Personal loans, MSME, Gold loans, Vehicle finance, etc.)
     5. Digital lending enablement
     6. LSP / Fintech partnership dependency
     7. Customer types (Retail, Corporate, Agriculture, etc.)
     8. Operating geographies (Pan-India, Rural, etc.)
     9. Statutory carve-outs & exceptions (e.g. agricultural gold loans exempt from auction timelines)
   - Outputs:
     - `APPLICABLE` (Confidence: 90%–98% High)
     - `NOT_APPLICABLE` (Confidence: 95% High)
     - `NEEDS_HUMAN_REVIEW` (Confidence: 45%–60% Low/Medium)
   - **Zero Hallucination Guarantee:** Flags missing company data or ambiguous regulatory phrasing as `NEEDS_HUMAN_REVIEW` instead of guessing.

4. **Evidence & Printable Audit Dossier (`/assessments/<id>`)**
   - Verbatim regulatory clause citations with exact page numbers.
   - Matrix of conditions satisfied vs. conditions not satisfied.
   - Full evaluation rationale written for compliance officers.
   - Print-optimised layout (`window.print()`) for formal regulatory audit filings.

5. **Human Review Queue & CCO Sign-Off (`/reviews`)**
   - Enqueues all assessments flagged with missing fields or ambiguous clauses.
   - Compliance Officers can record their formal determination (`APPLICABLE` or `NOT_APPLICABLE`), submit legal audit justification comments, and affix their digital sign-off.
   - Maintains an immutable historical sign-off register.

6. **Assessment History & Side-by-Side Comparison (`/history`, `/history/compare`)**
   - Searchable, filterable audit history table by NBFC entity.
   - Side-by-side comparator tool highlighting differences between two assessments (e.g. evaluating company profile v1 vs v2, or comparing two different NBFCs against the same regulation).

7. **Automatic Ingestion Readiness API (`POST /api/regulatory-updates/ingest`)**
   - Machine-to-machine REST contract ready for automated RBI circular scrapers and webhooks.

---

## 2. Platform Architecture & Directory Structure

```
NBFC/
├── run.py                                   # FastAPI ASGI launcher with Uvicorn (http://127.0.0.1:5000)
├── requirements.txt                         # Dependencies (FastAPI, Uvicorn, Pydantic, Jinja2, etc.)
├── README.md                                # Platform documentation
│
├── compli_core/                             # Core Regulatory Intelligence
│   ├── data/
│   │   └── complyr.db                       # Relational SQLite database
│   ├── db/
│   │   ├── database.py                      # SQLite connection & schema initialization
│   │   ├── repository.py                    # CRUD repository with versioning & snapshots
│   │   └── seed_data.py                     # Synthetic demo profiles & regulations seeder
│   ├── decision_engine/
│   │   └── engine.py                        # Deterministic 9-dimension applicability engine
│   └── utils/
│       └── pdf_extractor.py                 # Pure-Python PDF stream extractor & clause segmenter
│
├── web/                                     # Web Dashboard & REST API
│   ├── app.py                               # FastAPI application, Pydantic models, OpenAPI docs & routes
│   ├── static/css/style.css                 # Custom enterprise styling & print CSS
│   └── templates/
│       ├── base.html                        # Master layout with brand sidebar & context banner
│       ├── overview.html                    # Compliance overview with 6 core KPI metrics
│       ├── profiles.html                    # Company profile onboarding & registry
│       ├── profile_edit.html                # Edit profile with version increment notice
│       ├── regulations.html                 # Regulatory document library (Demo & Live modes)
│       ├── regulation_detail.html           # Clause-by-clause inspector & obligation matrix
│       ├── assess.html                      # Applicability assessment execution workspace
│       ├── assessment_detail.html           # Printable evidence audit dossier & CCO sign-off
│       ├── history.html                     # Full assessment audit log with company filter
│       ├── compare.html                     # Side-by-side assessment comparison tool
│       └── reviews.html                     # Human review queue & governance sign-off form
│
└── tests/                                   # Automated Test Suite
    ├── test_applicability_assessment.py     # 10 mandatory scenario tests (Section 13)
    ├── test_fastapi_backend.py              # 16 FastAPI route, Pydantic schema & OpenAPI tests
    ├── test_routes.py                       # Route test wrapper ensuring full test runner compatibility
    ├── test_agent3.py                       # Applicability agent domain tests
    ├── test_agent4.py                       # Impact agent domain tests
    └── test_traceability.py                 # End-to-end audit traceability tests
```

---

## 3. Database Architecture & Data Model

The application uses a relational SQLite database stored at `compli_core/data/complyr.db`.

```
┌──────────────────┐          ┌───────────────────────┐
│    companies     │◄─────────┤    company_history    │
│  (id, version)   │          │ (company_id, version) │
└────────┬─────────┘          └───────────────────────┘
         │
         │ 1:N
         ▼
┌──────────────────┐          ┌───────────────────────┐
│   assessments    │─────────►│      regulations      │
│(assessment_id)   │          │     (id, version)     │
└──────────────────┘          └──────────┬────────────┘
                                         │ 1:N
                                         ▼
                              ┌───────────────────────┐
                              │  regulation_clauses   │
                              │ (clause_id, reg_id)   │
                              └───────────────────────┘
```

### Table Schemas:
1. **`companies`**: Current active profile for each NBFC (`id`, `name`, `layer`, `is_deposit_taking`, `asset_size_cr`, `products_offered`, `digital_lending_enabled`, `uses_lending_service_providers`, `customer_types`, `geographies`, `business_activities`, `version`, `updated_at`).
2. **`company_history`**: Archive of historical profile snapshots. Every update to a company increments its version counter and stores a snapshot here.
3. **`regulations`**: Ingested regulatory documents (`id`, `circular_number`, `title`, `issuing_authority`, `department`, `publication_date`, `effective_date`, `summary`, `is_demo_mode`, `version`).
4. **`regulation_clauses`**: Granular clauses parsed from the document (`clause_id`, `regulation_id`, `clause_number`, `heading`, `page_number`, `text`, `criteria`, `is_ambiguous`, `exceptions`, `obligations`).
5. **`assessments`**: Immutable audit record of applicability evaluations (`assessment_id`, `company_id`, `company_version`, `regulation_id`, `regulation_version`, `status`, `confidence_score`, `short_summary`, `detailed_explanation`, `conditions_satisfied`, `conditions_not_satisfied`, `missing_information`, `supporting_clauses`, `human_review_status`, `reviewer_name`, `reviewer_comments`, `reviewed_at`).

---

## 4. Quick Start: How to Run the Application

### 1. Prerequisites
- Python 3.10 or higher.
- Install dependencies:
  ```bash
  pip install -r requirements.txt
  ```

### 2. Launch the Platform (Uvicorn ASGI Server)
From the project root directory, run:
```bash
python run.py
```

The database will automatically initialize and seed with baseline demonstrative data on first launch.

### 3. Access Interfaces
- **Web Dashboard:**
  ```
  http://127.0.0.1:5000
  ```
- **Interactive OpenAPI / Swagger UI:**
  ```
  http://127.0.0.1:5000/docs
  ```
- **ReDoc Interactive API Reference:**
  ```
  http://127.0.0.1:5000/redoc
  ```

---

## 5. UI Walkthrough & Verification Steps

| Page | URL | Purpose & Features |
|---|---|---|
| **Overview** | `/` | 6 live KPI metric cards (Total Entities, Frameworks, Assessments, Applicable, Not Applicable, Pending Reviews) + recent assessments. |
| **Company Profiles** | `/profiles` | Register new NBFC profiles or inspect active ones across Base, Middle, Upper, and Top layers. |
| **Edit Profile** | `/profiles/<id>/edit` | Update entity attributes (e.g. increase asset size from ₹450 Cr to ₹1,200 Cr); triggers version increment without altering historical records. |
| **Regulatory Documents** | `/regulations` | Browse frameworks with DEMO vs LIVE filter, upload manual PDF circulars, or paste structured text. |
| **Clause Inspector** | `/regulations/<id>` | Inspect discrete clauses, criteria thresholds, obligations, and exceptions. |
| **Applicability Assessment** | `/assess` | Select company and regulation; runs instant deterministic evaluation with clause evidence. |
| **Assessment Dossier** | `/assessments/<id>` | Printable formal legal audit record with verbatim citations, criteria matrix, and CCO signature block. |
| **Assessment History** | `/history` | Full historical audit table with entity filter, date stamps, and link to dossiers. |
| **Side-by-Side Comparison** | `/history/compare` | Compare two assessments side-by-side to inspect version changes or multi-company divergences. |
| **Human Review Queue** | `/reviews` | Review queue for assessments with missing data or ambiguous text; submit compliance officer sign-offs. |

---

## 6. Automated Testing

The automated test suite covers the FastAPI backend endpoints, Pydantic schemas, database transactions, and 100% of the functional requirements including the 10 mandatory scenarios from Section 13 of the specification.

### Run FastAPI Backend Tests:
```bash
python -m unittest tests/test_fastapi_backend.py
```

### Run Applicability Engine & Scenario Tests:
```bash
python -m unittest tests/test_applicability_assessment.py
```

### Run Agent Domain & Traceability Tests:
```bash
python -m unittest tests/test_agent3.py
python -m unittest tests/test_agent4.py
python -m unittest tests/test_traceability.py
```

### Mandatory Scenarios Tested (`tests/test_applicability_assessment.py`):
1. **Clearly Applies:** NovaFin (Digital Lending NBFC) against Digital Lending Directive $\rightarrow$ `APPLICABLE` (High Confidence).
2. **Clearly Does Not Apply:** Swarna Suraksha (Gold Loans NBFC) against Public Deposit Reserve Framework $\rightarrow$ `NOT_APPLICABLE` (Deposit condition not met).
3. **Threshold-Based Applicability:** SBR Middle Layer Framework applying strictly to NBFCs with asset size $\ge$ ₹1,000 Cr.
4. **Activity-Based Applicability:** Digital Lending Directive applying strictly to entities engaging in digital lending or LSP partnerships.
5. **Carve-Out / Exception:** Gold-backed lending policy with agricultural crop loans explicitly carved out from auction timelines.
6. **Multiple Simultaneous Conditions:** Regulation requiring Deposit-Taking AND Asset Size $\ge$ ₹1,000 Cr AND Upper Layer status.
7. **Missing Critical Profile Information:** Entity with `None` for LSP usage evaluated against Digital Lending Directive $\rightarrow$ `NEEDS_HUMAN_REVIEW`.
8. **Multi-Company Divergence:** Two different NBFCs evaluated against the same regulation produce different determinations without data bleed.
9. **Company Profile Versioning:** Updating a company profile increments version counter while previous assessment retains historical version snapshot.
10. **Regulatory Document Versioning:** New version of a regulation preserves past assessment records and tracks version history.

---

## 7. Automatic Regulatory Ingestion API (Section 7)

Complyr provides a ready-to-integrate REST endpoint for automated upstream circular crawlers:

```http
POST /api/regulatory-updates/ingest
Content-Type: application/json

{
  "circular_number": "RBI/2026/104",
  "title": "Master Direction – Reserve Bank of India (Scale Based Regulation) 2026",
  "issuing_authority": "Reserve Bank of India",
  "department": "Department of Regulation",
  "publication_date": "2026-03-15",
  "effective_date": "2026-06-01",
  "summary": "Updated capital adequacy norms for Middle and Upper Layer NBFCs.",
  "is_demo_mode": false,
  "document_scope_criteria": {
    "applicable_layers": ["NBFC-ML", "NBFC-UL", "NBFC-TL"]
  },
  "clauses": [
    {
      "clause_number": "Section 12.1",
      "heading": "Minimum Tier 1 Capital Ratio",
      "page_number": 14,
      "text": "Every NBFC in the Middle Layer and Upper Layer shall maintain a minimum Tier 1 capital ratio of 10%.",
      "criteria": {
        "applicable_layers": ["NBFC-ML", "NBFC-UL", "NBFC-TL"]
      },
      "obligations": ["Submit quarterly CRAR return on XBRL portal"]
    }
  ]
}
```

**Response (201 Created):**
```json
{
  "status": "SUCCESS",
  "message": "Regulatory document ingested successfully into Live Document repository.",
  "regulation": {
    "id": "REG-RBI-2026-104",
    "version": 1,
    "is_demo_mode": false
  },
  "detection_timestamp": "2026-03-15T10:00:00Z"
}
```

---

## 8. Compliance & Governance Standards

- **Zero Fabricated Citations:** The engine only matches against verbatim text present in uploaded or ingested regulatory documents.
- **Fail-Safe Discretion Handling:** Whenever regulatory text uses non-numeric or subjective phrasing (e.g. *"significant growth"* or *"reasonable period"*), the engine refuses to guess and routes the decision to the **Human Review Queue**.
- **Data Isolation:** Different NBFC profiles and assessment audit logs are strictly compartmentalized with relational foreign keys.
