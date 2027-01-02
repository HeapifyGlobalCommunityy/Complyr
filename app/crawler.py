import hashlib
import logging
import time
from defusedxml import ElementTree as ET
from dataclasses import dataclass
from datetime import date
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from sqlalchemy import select
from sqlalchemy import func

from app.config import RBI_SOURCES, settings
from app.db import SessionLocal, init_db
from app.extract import extract_pdf, make_chunks
from app.models import Document, DocumentVersion, TextChunk
from app.security import MAX_PDF_BYTES, safe_fetch, validate_rbi_url
from app.storage import put_pdf

logger = logging.getLogger(__name__)


@dataclass
class Candidate:
    url: str
    title: str
    source_name: str
    listing_url: str
    publication_date: date | None = None


class RBIHumanVerificationRequired(RuntimeError):
    """RBI returned a human-verification page instead of the requested document."""


def allowed_rbi_url(url: str) -> bool:
    try:
        validate_rbi_url(url, resolve_dns=False)
        return True
    except ValueError:
        return False


def parse_date(value: str | None):
    if not value:
        return None
    try:
        return date_parser.parse(value, fuzzy=True).date()
    except (ValueError, TypeError, OverflowError):
        return None


def fetch(client: httpx.Client, url: str) -> httpx.Response:
    body, headers = safe_fetch(client, url, max_bytes=MAX_PDF_BYTES)
    return httpx.Response(status_code=200, headers=headers, content=body, request=httpx.Request("GET", url))


def pdf_links(client: httpx.Client, url: str, title: str, source_name: str, listing_url: str, published=None):
    if not allowed_rbi_url(url):
        return []
    if url.lower().split("?")[0].endswith(".pdf"):
        return [Candidate(url, title, source_name, listing_url, parse_date(published))]
    try:
        response = fetch(client, url)
        content_type = response.headers.get("content-type", "").lower()
        if "pdf" in content_type or response.content.startswith(b"%PDF"):
            return [Candidate(url, title, source_name, listing_url, parse_date(published))]
        soup = BeautifulSoup(response.text, "html.parser")
    except Exception as exc:
        logger.warning("Could not inspect RBI item %s: %s", url, exc)
        return []
    found = []
    for anchor in soup.select("a[href]"):
        href = urljoin(url, anchor.get("href", ""))
        if allowed_rbi_url(href) and href.lower().split("?")[0].endswith(".pdf"):
            found.append(Candidate(href, title or anchor.get_text(" ", strip=True), source_name, listing_url, parse_date(published)))
    return found


def discover_rss(client: httpx.Client, source_name: str, url: str, limit: int):
    response = fetch(client, url)
    root = ET.fromstring(response.content)
    items = root.findall(".//item")
    if not items:
        items = root.findall(".//{*}entry")
    candidates = {}
    for item in items:
        if len(candidates) >= limit:
            break
        title = (item.findtext("title") or item.findtext("{*}title") or "RBI update").strip()
        link = item.findtext("link") or item.findtext("{*}link")
        if not link:
            atom_link = item.find("{*}link")
            link = atom_link.get("href") if atom_link is not None else None
        published = item.findtext("pubDate") or item.findtext("{*}published") or item.findtext("{*}updated")
        if link:
            found = pdf_links(client, urljoin(url, link.strip()), title, source_name, url, published)
            for candidate in found:
                candidates.setdefault(candidate.url, candidate)
                if len(candidates) >= limit:
                    break
    return list(candidates.values())


def discover_listing(client: httpx.Client, source_name: str, url: str, limit: int):
    soup = BeautifulSoup(fetch(client, url).text, "html.parser")
    candidates = {}
    for anchor in soup.select("a[href]"):
        if len(candidates) >= limit:
            break
        title = anchor.get_text(" ", strip=True)
        href = urljoin(url, anchor.get("href", ""))
        if not title or not allowed_rbi_url(href):
            continue
        # Seed the first corpus with NBFC directions; broader RBI notifications are
        # discovered from the notifications feed and listing below.
        if source_name == "rbi_master_directions" and not any(
            term in title.lower() for term in ("non-banking financial", "nbfc")
        ):
            continue
        lower_url = href.lower().split("?")[0]
        if lower_url.endswith(".pdf"):
            candidates.setdefault(href, Candidate(href, title, source_name, url))
        elif any(key in href.lower() for key in ("notificationuser.aspx?id=", "bs_viewmasdirections", "bs_viewnbfcnotification.aspx?")):
            found = pdf_links(client, href, title, source_name, url)
            for candidate in found:
                candidates.setdefault(candidate.url, candidate)
                if len(candidates) >= limit:
                    break
    return list(candidates.values())


def process_candidate(candidate: Candidate, client: httpx.Client):
    response = fetch(client, candidate.url)
    content_type = response.headers.get("content-type", "").lower()
    return process_pdf_content(candidate, response.content, content_type)


def process_pdf_content(candidate: Candidate, content: bytes, content_type="application/pdf"):
    # Accept a PDF signature within the first 1 KiB; reject HTML even if a server
    # mistakenly labels its verification page as application/pdf.
    pdf_header = content.find(b"%PDF-")
    if pdf_header < 0 or pdf_header > 1024:
        body_start = content[:2000].decode("utf-8", errors="ignore").lower()
        if any(marker in body_start for marker in ("human visitor", "captcha", "support id", "what code is in the image")):
            raise RBIHumanVerificationRequired(
                "RBI returned a human-verification page (HTTP 200), not a PDF. "
                "Automated download is blocked for this request."
            )
        raise ValueError(f"RBI URL did not return a PDF (content-type: {content_type or 'unknown'})")
    digest = hashlib.sha256(content).hexdigest()
    with SessionLocal() as session:
        doc = session.scalar(select(Document).where(Document.source_url == candidate.url))
        if doc:
            existing = session.scalar(select(DocumentVersion.id).where(
                DocumentVersion.document_id == doc.id,
                DocumentVersion.sha256 == digest,
            ))
            if existing:
                version = session.get(DocumentVersion, existing)
                if candidate.publication_date and version and not version.publication_date:
                    version.publication_date = candidate.publication_date
                    session.commit()
                    return "metadata_updated"
                return "unchanged"
        pages, extraction_method, page_count, page_quality = extract_pdf(content)
        full_text, chunks = make_chunks(pages)
        if not full_text.strip():
            raise ValueError("PDF extraction and OCR produced no text")

        if doc is None:
            doc = Document(
                source_url=candidate.url,
                source_page_url=candidate.listing_url,
                source_name=candidate.source_name,
                title=candidate.title[:1000],
            )
            session.add(doc)
            session.flush()
        key = f"rbi/{doc.id}/{digest}.pdf"
        put_pdf(key, content)
        version = DocumentVersion(
            document_id=doc.id,
            sha256=digest,
            object_key=key,
            content_type=content_type or "application/pdf",
            publication_date=candidate.publication_date,
            page_count=page_count,
            extraction_method=extraction_method,
            normalized_text=full_text,
            page_quality=page_quality,
        )
        session.add(version)
        session.flush()
        for chunk in chunks:
            row = TextChunk(version_id=version.id, **chunk)
            session.add(row)
            session.flush()
            session.execute(
                TextChunk.__table__.update()
                .where(TextChunk.id == row.id)
                .values(search_vector=func.to_tsvector("english", row.content))
            )
        workflow_id = None
        if settings.auto_pipeline_enabled:
            from orchestration.ingestion import enqueue_persisted_regulatory

            workflow_id = enqueue_persisted_regulatory(session, version)
        # The extracted version and Graph A request commit (or roll back) together.
        session.commit()
    if workflow_id:
        try:
            from app.celery_app import celery_app

            celery_app.send_task(
                "app.tasks.run_regulatory_workflow_task",
                args=[workflow_id],
            )
        except Exception as exc:
            logger.warning("Regulatory workflow %s saved; recovery will retry notification (%s)",
                           workflow_id, type(exc).__name__)
    return "ingested"


def crawl_rbi():
    init_db()
    results = {"ingested": 0, "unchanged": 0, "failed": 0, "discovered": 0}
    timeout = httpx.Timeout(45, connect=15)
    headers = {"User-Agent": settings.user_agent}
    with httpx.Client(timeout=timeout, headers=headers, follow_redirects=False) as client:
        candidates = {}
        for source_name, url, source_type in RBI_SOURCES:
            remaining = settings.max_documents_per_run - len(candidates)
            if remaining <= 0:
                logger.info("Discovery limit reached; leaving remaining RBI listings for a later run")
                break
            try:
                found = discover_rss(client, source_name, url, remaining) if source_type == "rss" else discover_listing(client, source_name, url, remaining)
                for candidate in found:
                    candidates.setdefault(candidate.url, candidate)
                logger.info("Found %d documents from %s", len(found), source_name)
            except Exception as exc:
                logger.exception("Source discovery failed for %s", url)
                save_failure(url, source_name, str(exc))
            time.sleep(0.5)
        # Discovery and processing share one cap, so a small run does not inspect
        # every detail page before it starts downloading PDFs.
        unique = list(candidates.values())
        results["discovered"] = len(unique)
        blocked_hosts = set()
        for item in unique:
            host = (urlparse(item.url).hostname or "").lower()
            if host in blocked_hosts:
                results.setdefault("skipped_after_verification_block", 0)
                results["skipped_after_verification_block"] += 1
                continue
            try:
                result = process_candidate(item, client)
                results.setdefault(result, 0)
                results[result] += 1
            except Exception as exc:
                logger.exception("Ingestion failed for %s", item.url)
                save_failure(item.url, item.source_name, str(exc))
                results["failed"] += 1
                if isinstance(exc, RBIHumanVerificationRequired):
                    blocked_hosts.add(host)
                    logger.error("Skipping remaining RBI downloads from %s for this crawl because human verification is required", host)
            time.sleep(0.5)
    logger.info("Crawl complete: %s", results)
    return results


def save_failure(url: str, source_name: str, error: str):
    try:
        from app.models import IngestionFailure

        with SessionLocal() as session:
            session.add(IngestionFailure(source_url=url, source_name=source_name, error=error[:4000]))
            session.commit()
    except Exception:
        logger.exception("Could not persist ingestion failure for %s", url)
