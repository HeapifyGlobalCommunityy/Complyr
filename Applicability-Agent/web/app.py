"""
COMPLYR — Regulatory Applicability Assessment System
High-Performance FastAPI Web Application & OpenAPI REST Platform.
Indian NBFC Compliance Operating System (RBI Scale Based Regulation).
Zero agent branding.
"""

import os
import sys
import json
import re
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from urllib.parse import urlencode

from fastapi import FastAPI, Request, Response, Form, File, UploadFile, HTTPException, Query, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
import httpx

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from compli_core.db.database import init_database
from compli_core.db.repository import ComplyrRepository, _company_scope
from compli_core.db.seed_data import seed_database
from compli_core.decision_engine.engine import ApplicabilityDecisionEngine
from compli_core.utils.pdf_extractor import RegulatoryTextExtractor

# Initialize database and baseline seed data if needed
init_database()
if len(ComplyrRepository.get_companies()) == 0:
    seed_database()

app = FastAPI(
    title="COMPLYR — Regulatory Applicability Assessment System",
    description="Regulatory Compliance Operating System for Indian NBFCs (Reserve Bank of India SBR).",
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json"
)

# All authenticated profile and assessment access is scoped to the tenant
# returned by the unified API's shared API-key validator.
@app.middleware("http")
async def tenant_api_key_authentication(request: Request, call_next):
    public_paths = {"/health", "/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"}
    if request.url.path in public_paths or request.url.path.startswith("/static/") or request.method == "OPTIONS":
        return await call_next(request)

    authorization = request.headers.get("Authorization", "")
    scheme, _, raw_key = authorization.partition(" ")
    if scheme.lower() != "bearer" or not raw_key:
        return JSONResponse({"detail": "A valid Complyr API key is required"}, status_code=401,
                            headers={"WWW-Authenticate": "Bearer"})
    auth_url = os.getenv("COMPLYR_AUTH_URL", "http://api:8000/internal/auth/me")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(auth_url, headers={"Authorization": f"Bearer {raw_key}"})
    except httpx.HTTPError:
        return JSONResponse({"detail": "Authentication service is unavailable"}, status_code=503)

    if response.status_code in {401, 403}:
        try:
            detail = response.json().get("detail", "Invalid API key")
        except (ValueError, AttributeError):
            detail = "Invalid API key"
        return JSONResponse({"detail": detail}, status_code=response.status_code,
                            headers={"WWW-Authenticate": "Bearer"} if response.status_code == 401 else None)
    if response.is_error:
        return JSONResponse({"detail": "Authentication service is unavailable"}, status_code=503)

    try:
        principal = response.json()
        tenant_id = principal["tenant_id"]
        company_id = principal.get("applicability_company_id")
        scopes = principal["scopes"]
    except (ValueError, KeyError, TypeError):
        return JSONResponse({"detail": "Authentication service returned an invalid response"}, status_code=503)
    required_scope = "applicability:read" if request.method in {"GET", "HEAD"} else "applicability:write"
    if not isinstance(scopes, list) or required_scope not in scopes:
        return JSONResponse({"detail": f"API key lacks required scope: {required_scope}"}, status_code=403)
    if not company_id:
        return JSONResponse({"detail": "No Applicability profile is linked to this NBFC tenant"}, status_code=403)

    token = _company_scope.set(company_id)
    request.state.tenant_id = tenant_id
    request.state.applicability_company_id = company_id
    request.state.scopes = scopes
    try:
        if ComplyrRepository.get_company(company_id) is None:
            return JSONResponse({"detail": "No Applicability profile is linked to this NBFC tenant"}, status_code=403)
        return await call_next(request)
    finally:
        _company_scope.reset(token)

# Add Flask-compatible path property on Starlette Request for template compatibility
if not hasattr(Request, "path"):
    Request.path = property(lambda self: self.url.path)

# Static files mounting
static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

# Templates setup
templates_dir = os.path.join(os.path.dirname(__file__), "templates")
templates = Jinja2Templates(directory=templates_dir)
templates.env.globals["get_flashed_messages"] = lambda *args, **kwargs: []


# -------------------------------------------------------------------------
# Dynamic url_for Helper & Context Provider for Starlette Templates
# -------------------------------------------------------------------------
ROUTES_PATH_MAP = {
    "index": "/",
    "profiles": "/profiles",
    "profiles_view": "/profiles",
    "profiles_create": "/profiles",
    "profile_edit_view": "/profiles/{company_id}/edit",
    "edit_profile_view": "/profiles/{company_id}/edit",
    "edit_profile_submit": "/profiles/{company_id}/edit",
    "edit_profile": "/profiles/{company_id}/edit",
    "regulations": "/regulations",
    "regulations_view": "/regulations",
    "regulations_upload": "/regulations",
    "regulation_detail": "/regulations/{reg_id}",
    "assess": "/assess",
    "assess_get": "/assess",
    "assess_post": "/assess",
    "history_view": "/history",
    "assessment_detail": "/assessments/{assessment_id}",
    "compare_assessments": "/history/compare",
    "reviews_view": "/reviews",
    "submit_review": "/reviews/{assessment_id}/submit",
    "workflow": "/assess",
    "applicability": "/assess"
}


def make_url_for(request: Optional[Request] = None):
    """
    Template-compatible url_for resolver that supports both Starlette
    path params and Flask-style query params & 'filename' for static assets.
    """
    def _url_for(name: str, **kwargs) -> str:
        if name == "static":
            path = kwargs.get("path") or kwargs.get("filename", "")
            return f"/static/{path}"

        path_template = ROUTES_PATH_MAP.get(name)
        if not path_template:
            if request:
                try:
                    return str(request.url_for(name, **kwargs))
                except Exception:
                    pass
            return f"/{name}"

        needed_params = re.findall(r"\{(\w+)\}", path_template)
        path_kwargs = {}
        query_kwargs = {}
        for k, v in kwargs.items():
            if k in needed_params:
                path_kwargs[k] = v
            else:
                query_kwargs[k] = v

        url = path_template.format(**path_kwargs)
        if query_kwargs:
            url += "?" + urlencode(query_kwargs)
        return url

    return _url_for


templates.env.globals["url_for"] = make_url_for()


def render_template(request: Request, template_name: str, **context):
    """Render Jinja2 template with global corporate state injected."""
    companies = ComplyrRepository.get_companies()
    pending_reviews = ComplyrRepository.get_pending_reviews()
    active_id = request.query_params.get("company_id") or (companies[0]["id"] if companies else None)
    active_company = next((c for c in companies if c["id"] == active_id), companies[0] if companies else None)

    ctx = {
        "request": request,
        "url_for": make_url_for(request),
        "get_flashed_messages": lambda *args, **kwargs: [],
        "g_active_company": active_company,
        "g_all_companies": companies,
        "g_pending_review_count": len(pending_reviews),
        "g_total_assessments_count": len(ComplyrRepository.get_assessments()),
    }
    ctx.update(context)
    return templates.TemplateResponse(request=request, name=template_name, context=ctx)


# -------------------------------------------------------------------------
# Pydantic Schemas for Strict OpenAPI Validation & API Contracts
# -------------------------------------------------------------------------
class CompanyCreateSchema(BaseModel):
    id: Optional[str] = None
    name: str = Field(..., description="Legal company name of NBFC")
    registration_number: Optional[str] = None
    layer: Optional[str] = Field(None, description="NBFC-BL, NBFC-ML, NBFC-UL, NBFC-TL")
    is_deposit_taking: Optional[bool] = None
    asset_size_cr: Optional[float] = None
    products_offered: Optional[List[str]] = []
    digital_lending_enabled: Optional[bool] = None
    uses_lending_service_providers: Optional[bool] = None
    customer_types: Optional[List[str]] = ["retail"]
    geographies: Optional[List[str]] = ["pan_india"]
    business_activities: Optional[List[str]] = []


class CompanyUpdateSchema(BaseModel):
    name: Optional[str] = None
    registration_number: Optional[str] = None
    layer: Optional[str] = None
    is_deposit_taking: Optional[bool] = None
    asset_size_cr: Optional[float] = None
    products_offered: Optional[List[str]] = None
    digital_lending_enabled: Optional[bool] = None
    uses_lending_service_providers: Optional[bool] = None


class IngestRegulatoryUpdateSchema(BaseModel):
    regulation_id: Optional[str] = None
    circular_number: Optional[str] = None
    title: str = Field(..., description="Official title of the regulatory circular")
    issuing_authority: Optional[str] = "Reserve Bank of India"
    department: Optional[str] = "Department of Regulation"
    publication_date: str = Field(..., description="ISO publication date (YYYY-MM-DD)")
    effective_date: Optional[str] = None
    summary: Optional[str] = ""
    source_url: Optional[str] = None
    document_url: Optional[str] = None
    is_demo_mode: Optional[bool] = False
    extracted_text: Optional[str] = ""
    clause_info: Optional[List[Dict[str, Any]]] = None
    clauses: Optional[List[Dict[str, Any]]] = None
    document_scope_criteria: Optional[Dict[str, Any]] = None
    version: Optional[int] = 1
    detection_timestamp: Optional[str] = None


class AssessmentRunRequestSchema(BaseModel):
    company_id: str = Field(..., description="Identifier of the target NBFC profile")
    regulation_id: str = Field(..., description="Identifier of the regulatory document")


# =========================================================================
# 1. COMPLIANCE OVERVIEW DASHBOARD
# =========================================================================

@app.get("/", response_class=HTMLResponse, summary="Compliance Overview Dashboard")
def index(request: Request):
    """Executive Compliance Overview Dashboard displaying active KPIs and recent assessments."""
    companies = ComplyrRepository.get_companies()
    regulations = ComplyrRepository.get_regulations()
    assessments = ComplyrRepository.get_assessments()
    pending_reviews = ComplyrRepository.get_pending_reviews()

    applicable_count = sum(1 for a in assessments if a["status"] == "APPLICABLE")
    not_applicable_count = sum(1 for a in assessments if a["status"] == "NOT_APPLICABLE")
    review_count = sum(1 for a in assessments if a["status"] == "NEEDS_HUMAN_REVIEW" or a["human_review_required"])

    return render_template(
        request,
        "overview.html",
        companies=companies,
        regulations=regulations,
        recent_assessments=assessments[:6],
        pending_reviews=pending_reviews[:4],
        stats={
            "total_companies": len(companies),
            "total_regulations": len(regulations),
            "total_assessments": len(assessments),
            "applicable_assessments": applicable_count,
            "not_applicable_assessments": not_applicable_count,
            "human_review_assessments": review_count
        }
    )


# =========================================================================
# 2. COMPANY PROFILES (ONBOARDING, EDIT, VERSIONING)
# =========================================================================

@app.get("/profiles", response_class=HTMLResponse, summary="Company Profiles Management View")
def profiles_view(request: Request):
    """View list of onboarded NBFC company profiles."""
    companies = ComplyrRepository.get_companies()
    return render_template(request, "profiles.html", companies=companies)


@app.post("/profiles", response_class=RedirectResponse, summary="Onboard New Company Profile")
def profiles_create(
    id: Optional[str] = Form(None),
    name: str = Form("Custom NBFC Ltd"),
    registration_number: Optional[str] = Form(None),
    layer: Optional[str] = Form(None),
    is_deposit_taking: Optional[str] = Form(None),
    asset_size_cr: Optional[str] = Form(None),
    digital_lending_enabled: Optional[str] = Form(None),
    uses_lending_service_providers: Optional[str] = Form(None),
    products: Optional[str] = Form("")
):
    """Onboard a new NBFC company profile from HTML form submission."""
    company_id = id or f"nbfc-{datetime.now().strftime('%y%m%d%H%M%S')}"
    is_deposit = True if is_deposit_taking == "true" else (False if is_deposit_taking == "false" else None)
    asset_size = float(asset_size_cr) if asset_size_cr and asset_size_cr.strip() else None
    digital_lending = True if digital_lending_enabled == "true" else (False if digital_lending_enabled == "false" else None)
    uses_lsp = True if uses_lending_service_providers == "true" else (False if uses_lending_service_providers == "false" else None)
    prods = [p.strip() for p in (products or "").split(",") if p.strip()]

    data = {
        "id": company_id,
        "name": name.strip(),
        "registration_number": (registration_number or "").strip() or None,
        "layer": layer,
        "is_deposit_taking": is_deposit,
        "asset_size_cr": asset_size,
        "products_offered": prods,
        "digital_lending_enabled": digital_lending,
        "uses_lending_service_providers": uses_lsp,
        "customer_types": ["retail"],
        "geographies": ["pan_india"],
        "business_activities": ["digital_lending"] if digital_lending else ["branch_based_lending"]
    }

    try:
        ComplyrRepository.create_company(data)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    return RedirectResponse(url="/profiles", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/profiles/{company_id}/edit", response_class=HTMLResponse, summary="Edit Company Profile View")
def edit_profile_view(request: Request, company_id: str):
    """Display profile edit form with version increment warning."""
    company = ComplyrRepository.get_company(company_id)
    if not company:
        return RedirectResponse(url="/profiles", status_code=status.HTTP_303_SEE_OTHER)
    return render_template(request, "profile_edit.html", company=company)


@app.post("/profiles/{company_id}/edit", response_class=RedirectResponse, summary="Submit Company Profile Edit")
def edit_profile_submit(
    company_id: str,
    name: str = Form(...),
    registration_number: Optional[str] = Form(None),
    layer: Optional[str] = Form(None),
    is_deposit_taking: Optional[str] = Form(None),
    asset_size_cr: Optional[str] = Form(None),
    digital_lending_enabled: Optional[str] = Form(None),
    uses_lending_service_providers: Optional[str] = Form(None),
    products: Optional[str] = Form("")
):
    """Update NBFC profile: increments version counter and archives previous snapshot."""
    company = ComplyrRepository.get_company(company_id)
    if not company:
        return RedirectResponse(url="/profiles", status_code=status.HTTP_303_SEE_OTHER)

    is_deposit = True if is_deposit_taking == "true" else (False if is_deposit_taking == "false" else None)
    asset_size = float(asset_size_cr) if asset_size_cr and asset_size_cr.strip() else None
    digital_lending = True if digital_lending_enabled == "true" else (False if digital_lending_enabled == "false" else None)
    uses_lsp = True if uses_lending_service_providers == "true" else (False if uses_lending_service_providers == "false" else None)
    prods = [p.strip() for p in (products or "").split(",") if p.strip()]

    update_payload = {
        "name": name.strip(),
        "registration_number": (registration_number or "").strip() or None,
        "layer": layer,
        "is_deposit_taking": is_deposit,
        "asset_size_cr": asset_size,
        "products_offered": prods,
        "digital_lending_enabled": digital_lending,
        "uses_lending_service_providers": uses_lsp
    }

    ComplyrRepository.update_company(company_id, update_payload)
    return RedirectResponse(url="/profiles", status_code=status.HTTP_303_SEE_OTHER)


# =========================================================================
# 3. REGULATORY DOCUMENTS (UPLOAD, EXTRACTION, CLAUSES)
# =========================================================================

@app.get("/regulations", response_class=HTMLResponse, summary="Regulatory Documents Library View")
def regulations_view(request: Request, mode: Optional[str] = None):
    """View regulatory frameworks with optional DEMO vs LIVE filter."""
    reg_list = ComplyrRepository.get_regulations(mode=mode)
    return render_template(request, "regulations.html", regulations=reg_list, filter_mode=mode)


@app.post("/regulations", response_class=RedirectResponse, summary="Upload Regulatory Document")
def regulations_upload(
    title: str = Form("Regulatory Document"),
    circular_number: Optional[str] = Form(None),
    publication_date: Optional[str] = Form(None),
    effective_date: Optional[str] = Form(None),
    summary: Optional[str] = Form(""),
    source_url: Optional[str] = Form(None),
    is_demo_mode: Optional[str] = Form(None),
    raw_text: Optional[str] = Form(""),
    pdf_file: Optional[UploadFile] = File(None)
):
    """Ingest a regulatory circular via manual PDF file upload or structured text paste."""
    circ_num = (circular_number or f"RBI/UPLOAD/{datetime.now().strftime('%Y/%m')}").strip()
    pub_date = (publication_date or datetime.now().strftime("%Y-%m-%d")).strip()
    eff_date = (effective_date or datetime.now().strftime("%Y-%m-%d")).strip()
    is_demo = is_demo_mode == "1"

    reg_id = f"REG-{datetime.now().strftime('%y%m%d%H%M%S')}"
    extracted_clauses = []
    final_raw_text = ""

    if pdf_file and hasattr(pdf_file, "filename") and pdf_file.filename:
        pdf_bytes = pdf_file.file.read()
        success, extracted_or_err, pages = RegulatoryTextExtractor.extract_text_from_pdf_bytes(pdf_bytes)
        if success:
            final_raw_text = extracted_or_err
            extracted_clauses = RegulatoryTextExtractor.segment_text_into_clauses(final_raw_text, regulation_id=reg_id)
        else:
            final_raw_text = f"Unextractable PDF: {extracted_or_err}"
    else:
        pasted = (raw_text or "").strip()
        if pasted:
            final_raw_text = pasted
            extracted_clauses = RegulatoryTextExtractor.segment_text_into_clauses(final_raw_text, regulation_id=reg_id)
        else:
            final_raw_text = (summary or "").strip()

    doc_analysis = RegulatoryTextExtractor.analyze_clause_text(final_raw_text)

    reg_data = {
        "id": reg_id,
        "circular_number": circ_num,
        "title": title.strip(),
        "issuing_authority": "Reserve Bank of India" if not is_demo else "Reserve Bank of India (Fictional Demo)",
        "department": "Department of Regulation",
        "publication_date": pub_date,
        "effective_date": eff_date,
        "summary": (summary or "").strip() or final_raw_text[:200],
        "source_url": (source_url or "").strip() or None,
        "document_url": None,
        "is_demo_mode": is_demo,
        "version": 1,
        "document_scope_criteria": doc_analysis.get("criteria", {}),
        "raw_text": final_raw_text,
        "clauses": extracted_clauses
    }

    try:
        ComplyrRepository.create_regulation(reg_data)
    except Exception as e:
        print(f"Error creating regulation: {e}")

    return RedirectResponse(url="/regulations", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/regulations/{reg_id}", response_class=HTMLResponse, summary="Regulation Details & Clause Inspector")
def regulation_detail(request: Request, reg_id: str):
    """Inspect granular parsed clauses, criteria, and obligations of a regulation."""
    reg = ComplyrRepository.get_regulation(reg_id)
    if not reg:
        return RedirectResponse(url="/regulations", status_code=status.HTTP_303_SEE_OTHER)
    return render_template(request, "regulation_detail.html", regulation=reg)


# =========================================================================
# 4. APPLICABILITY ASSESSMENT WORKFLOW
# =========================================================================

@app.get("/assess", response_class=HTMLResponse, summary="Applicability Assessment Workspace")
def assess_get(request: Request, company_id: Optional[str] = None, regulation_id: Optional[str] = None):
    """Applicability Assessment interactive workspace."""
    companies = ComplyrRepository.get_companies()
    regulations = ComplyrRepository.get_regulations()

    selected_company_id = company_id or (companies[0]["id"] if companies else None)
    selected_reg_id = regulation_id or (regulations[0]["id"] if regulations else None)

    selected_company = ComplyrRepository.get_company(selected_company_id) if selected_company_id else None
    selected_reg = ComplyrRepository.get_regulation(selected_reg_id) if selected_reg_id else None

    return render_template(
        request,
        "assess.html",
        companies=companies,
        regulations=regulations,
        selected_company=selected_company,
        selected_reg=selected_reg,
        assessment=None
    )


@app.post("/assess", response_class=HTMLResponse, summary="Execute Applicability Assessment")
def assess_post(
    request: Request,
    company_id: str = Form(...),
    regulation_id: str = Form(...)
):
    """Execute live applicability assessment for the selected company and regulation."""
    company = ComplyrRepository.get_company(company_id)
    reg = ComplyrRepository.get_regulation(regulation_id)

    assessment_result = None
    if company and reg:
        result_dict = ApplicabilityDecisionEngine.evaluate(company, reg)
        assessment_result = ComplyrRepository.save_assessment(result_dict)

    companies = ComplyrRepository.get_companies()
    regulations = ComplyrRepository.get_regulations()

    return render_template(
        request,
        "assess.html",
        companies=companies,
        regulations=regulations,
        selected_company=company,
        selected_reg=reg,
        assessment=assessment_result
    )


# =========================================================================
# 5. ASSESSMENT HISTORY & COMPARISON
# =========================================================================

@app.get("/history", response_class=HTMLResponse, summary="Assessment History Log")
def history_view(request: Request, company_id: Optional[str] = None):
    """Searchable audit history table with company filter."""
    all_assessments = ComplyrRepository.get_assessments()
    if company_id:
        assessments = [a for a in all_assessments if a["company_id"] == company_id]
    else:
        assessments = all_assessments

    companies = ComplyrRepository.get_companies()
    return render_template(request, "history.html", assessments=assessments, companies=companies, company_filter=company_id)


@app.get("/assessments/{assessment_id}", response_class=HTMLResponse, summary="Detailed Assessment Audit Dossier")
def assessment_detail(request: Request, assessment_id: str):
    """Formal printable compliance audit dossier with verbatim citations and CCO attestation."""
    assessment = ComplyrRepository.get_assessment(assessment_id)
    if not assessment:
        return RedirectResponse(url="/history", status_code=status.HTTP_303_SEE_OTHER)
    return render_template(request, "assessment_detail.html", assessment=assessment)


@app.get("/history/compare", response_class=HTMLResponse, summary="Side-by-Side Assessment Comparison")
def compare_assessments(request: Request, id1: Optional[str] = None, id2: Optional[str] = None):
    """Side-by-side comparator inspecting version evolution or multi-company divergences."""
    assessments = ComplyrRepository.get_assessments()
    a1 = ComplyrRepository.get_assessment(id1) if id1 else (assessments[0] if len(assessments) > 0 else None)
    a2 = ComplyrRepository.get_assessment(id2) if id2 else (assessments[1] if len(assessments) > 1 else None)

    return render_template(request, "compare.html", a1=a1, a2=a2, assessments=assessments)


# =========================================================================
# 6. HUMAN REVIEW QUEUE & CCO SIGN-OFF
# =========================================================================

@app.get("/reviews", response_class=HTMLResponse, summary="Human Review & Sign-Off Queue")
def reviews_view(request: Request):
    """Human Review Queue for assessments flagged with missing fields or ambiguous clauses."""
    reviews = ComplyrRepository.get_pending_reviews()
    all_assessments = ComplyrRepository.get_assessments()
    reviewed_items = [a for a in all_assessments if a["human_review_status"] == "REVIEWED"]

    return render_template(request, "reviews.html", pending_reviews=reviews, reviewed_items=reviewed_items)


@app.post("/reviews/{assessment_id}/submit", response_class=RedirectResponse, summary="Submit Compliance Sign-Off")
def submit_review(
    assessment_id: str,
    reviewer_name: str = Form("Chief Compliance Officer"),
    reviewer_comments: str = Form("Verified by compliance officer."),
    final_status: Optional[str] = Form(None)
):
    """Submit formal compliance officer sign-off and audit notes."""
    ComplyrRepository.submit_human_review(
        assessment_id=assessment_id,
        reviewer_name=reviewer_name.strip(),
        reviewer_comments=reviewer_comments.strip(),
        final_status=final_status if final_status in ["APPLICABLE", "NOT_APPLICABLE", "NEEDS_HUMAN_REVIEW"] else None
    )

    return RedirectResponse(url="/reviews", status_code=status.HTTP_303_SEE_OTHER)


# =========================================================================
# 7. AUTOMATIC REGULATORY INGESTION READINESS API (SECTION 7)
# =========================================================================

@app.post("/api/regulatory-updates/ingest", status_code=status.HTTP_201_CREATED, summary="Automated Regulatory Circular Ingestion API")
def api_ingest_regulatory_update(payload: IngestRegulatoryUpdateSchema):
    """
    Contract endpoint ready for automated regulatory crawlers and webhooks.
    Accepts structured JSON circular payload and auto-segments clauses.
    """
    data = payload.model_dump()
    c_num = data.get("circular_number")
    reg_id = data.get("regulation_id")

    if not reg_id and c_num:
        reg_id = "REG-" + str(c_num).replace("/", "-").replace(" ", "-")

    if not reg_id:
        reg_id = f"REG-{datetime.now().strftime('%y%m%d%H%M%S')}"

    clauses = data.get("clause_info") or data.get("clauses") or []
    extracted_text = data.get("extracted_text") or ""

    if not clauses and extracted_text:
        clauses = RegulatoryTextExtractor.segment_text_into_clauses(extracted_text, regulation_id=reg_id)

    doc_analysis = RegulatoryTextExtractor.analyze_clause_text(extracted_text)

    reg_record = {
        "id": reg_id,
        "circular_number": c_num or reg_id,
        "title": data["title"],
        "issuing_authority": data.get("issuing_authority") or "Reserve Bank of India",
        "department": data.get("department") or "Department of Regulation",
        "publication_date": data["publication_date"],
        "effective_date": data.get("effective_date") or data["publication_date"],
        "summary": data.get("summary") or extracted_text[:200],
        "source_url": data.get("source_url"),
        "document_url": data.get("document_url"),
        "is_demo_mode": False,  # LIVE DOCUMENT MODE when ingested via official API
        "version": data.get("version") or 1,
        "document_scope_criteria": data.get("document_scope_criteria") or doc_analysis.get("criteria", {}),
        "raw_text": extracted_text,
        "clauses": clauses
    }

    try:
        created = ComplyrRepository.create_regulation(reg_record)
        return JSONResponse(
            status_code=status.HTTP_201_CREATED,
            content={
                "status": "SUCCESS",
                "message": "Regulatory document ingested successfully into Live Document repository.",
                "regulation": created,
                "detection_timestamp": data.get("detection_timestamp") or datetime.now(timezone.utc).isoformat()
            }
        )
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# =========================================================================
# 8. REST APIS FOR COMPANIES, REGULATIONS, AND ASSESSMENTS
# =========================================================================

@app.get("/api/companies", summary="List All Company Profiles")
def api_get_companies():
    """Retrieve all onboarded NBFC company profiles."""
    return ComplyrRepository.get_companies()


@app.post("/api/companies", status_code=status.HTTP_201_CREATED, summary="Create Company Profile")
def api_create_company(company: CompanyCreateSchema):
    """Programmatically register a new NBFC company profile."""
    data = company.model_dump()
    try:
        created = ComplyrRepository.create_company(data)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=created)


@app.get("/api/companies/{company_id}", summary="Get Company Profile Details")
def api_get_company_detail(company_id: str):
    """Retrieve detailed profile snapshot for a specific company."""
    c = ComplyrRepository.get_company(company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Company not found")
    return c


@app.put("/api/companies/{company_id}", summary="Update Company Profile")
def api_update_company(company_id: str, payload: CompanyUpdateSchema):
    """Update profile attributes; increments version and archives past snapshot."""
    updated = ComplyrRepository.update_company(company_id, payload.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Company not found")
    return updated


@app.get("/api/regulations", summary="List All Regulatory Frameworks")
def api_get_regulations(mode: Optional[str] = None):
    """List registered regulations with optional DEMO vs LIVE filtering."""
    return ComplyrRepository.get_regulations(mode=mode)


@app.post("/api/regulations", status_code=status.HTTP_201_CREATED, summary="Create Regulatory Framework")
def api_create_regulation(payload: IngestRegulatoryUpdateSchema):
    """Register a new regulatory framework."""
    data = payload.model_dump()
    try:
        created = ComplyrRepository.create_regulation(data)
        return JSONResponse(status_code=status.HTTP_201_CREATED, content=created)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/regulations/{reg_id}", summary="Get Regulation Details & Clauses")
def api_get_regulation_detail(reg_id: str):
    """Retrieve full regulatory document with all parsed clauses."""
    r = ComplyrRepository.get_regulation(reg_id)
    if not r:
        raise HTTPException(status_code=404, detail="Regulation not found")
    return r


@app.get("/api/assessments", summary="List Historical Assessments")
def api_get_assessments():
    """Retrieve all historical applicability assessments."""
    return ComplyrRepository.get_assessments()


@app.post("/api/assessments", status_code=status.HTTP_201_CREATED, summary="Execute Applicability Assessment API")
def api_create_assessment(assessment_in: AssessmentRunRequestSchema):
    """Execute live applicability assessment via API."""
    company = ComplyrRepository.get_company(assessment_in.company_id)
    reg = ComplyrRepository.get_regulation(assessment_in.regulation_id)
    if not company or not reg:
        raise HTTPException(status_code=404, detail="Invalid company_id or regulation_id")
    result = ApplicabilityDecisionEngine.evaluate(company, reg)
    saved = ComplyrRepository.save_assessment(result)
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=saved)


@app.get("/api/assessments/{assessment_id}", summary="Get Assessment Dossier")
def api_get_assessment_detail(assessment_id: str):
    """Retrieve detailed applicability assessment audit dossier."""
    a = ComplyrRepository.get_assessment(assessment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assessment not found")
    return a


# Backward compatibility redirects
@app.get("/workflow", response_class=RedirectResponse, include_in_schema=False)
def legacy_workflow():
    return RedirectResponse(url="/assess", status_code=status.HTTP_301_MOVED_PERMANENTLY)


@app.get("/applicability", response_class=RedirectResponse, include_in_schema=False)
def legacy_applicability():
    return RedirectResponse(url="/assess", status_code=status.HTTP_301_MOVED_PERMANENTLY)


if __name__ == "__main__":
    import uvicorn
    print("=" * 75)
    print(" COMPLYR — Regulatory Applicability Assessment System (FastAPI)")
    print(" Indian NBFC Compliance Operating System")
    print(" Interactive Swagger Docs: http://127.0.0.1:5000/docs")
    print(" Interactive ReDoc Docs:   http://127.0.0.1:5000/redoc")
    print(" Web Dashboard:            http://127.0.0.1:5000")
    print("=" * 75)
    uvicorn.run(app, host="127.0.0.1", port=5000)
