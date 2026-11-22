import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import DocumentVersion
from app.semantic_diff.models import SemanticDiffItem, SemanticDiffJob
from app.semantic_diff.schemas import ChangeCategory, ModalityShift, SemanticDiffItemSchema

logger = logging.getLogger(__name__)


def now_utc():
    return datetime.now(timezone.utc)


def sanitize_text(text: str) -> str:
    """Strip Table of Contents (dotted leader lines), page numbers, and running headers."""
    cleaned_lines = []
    for line in text.split("\n"):
        line_s = line.strip()
        # Skip Table of Contents lines (e.g. "Chapter I ... 5")
        if re.search(r"\.{3,}\s*\d+$", line_s):
            continue
        # Skip standalone page numbers or headers
        if re.match(r"^\d{1,3}$", line_s):
            continue
        if re.match(r"^(?:table of contents|index)\s*$", line_s, re.I):
            continue
        cleaned_lines.append(line)
    return "\n".join(cleaned_lines)


def find_char_offsets(text: str, excerpt: str) -> tuple[int, int]:
    """Find character start and end of excerpt in source text."""
    if not excerpt or not text:
        return 0, 0
    clean_sub = " ".join(excerpt.strip().split())
    clean_text = " ".join(text.split())
    idx = clean_text.find(clean_sub)
    if idx >= 0:
        return idx, idx + len(clean_sub)
    idx = text.find(excerpt.strip()[:100])
    if idx >= 0:
        return idx, idx + len(excerpt.strip())
    return 0, len(excerpt)


def parse_clauses_from_text(text: str) -> dict[str, str]:
    """Split normalized text into substantive clauses, ignoring preamble noise."""
    sanitized = sanitize_text(text)
    lines = sanitized.split("\n")
    clauses: dict[str, str] = {}
    current_key = "Preamble"
    buffer = []

    # Match substantive headings like "Chapter III - Digital Lending", "6. Due Diligence", "(1) Digital lending"
    header_pattern = re.compile(
        r"^(CHAPTER\s+[IVXLCDM\d]+.*|\d+\.\s+[A-Z].*|\([0-9ivxa-z]+\)\s+[A-Z].*)",
        re.IGNORECASE,
    )

    for line in lines:
        line_s = line.strip()
        if not line_s:
            continue
        m = header_pattern.match(line_s)
        if m and len(line_s) < 120:
            if buffer:
                content = "\n".join(buffer).strip()
                if len(content) > 30:
                    clauses[current_key] = content
                buffer = []
            current_key = line_s
            buffer.append(line_s)
        else:
            buffer.append(line_s)

    if buffer:
        content = "\n".join(buffer).strip()
        if len(content) > 30:
            clauses[current_key] = content

    return clauses


def extract_regulatory_thresholds(text: str) -> list[str]:
    """Extract only genuine financial and compliance thresholds (currency, percentages, durations).
    Filters out statute years (e.g. 1934, 2025) and bare section numbers.
    """
    pattern = re.compile(
        r"(?:(?:₹|rs\.?|inr)\s*[\d,]+(?:\.\d+)?\s*(?:crore|lakh)?|"
        r"[\d,]+(?:\.\d+)?\s*(?:crore|lakh)|"
        r"[\d.]+\s*(?:%|percent|per cent)|"
        r"\b\d+\s*(?:days?|weeks?|months?|years?)\b|"
        r"\b(?:ltv|crar|car)\s*(?:of\s*)?[\d.]+\s*%)",
        re.IGNORECASE,
    )
    raw_matches = pattern.findall(text)
    clean = []
    for m in raw_matches:
        m_s = m.strip()
        # Ignore standalone years like "2025", "2024", "1934"
        if re.match(r"^(?:19|20)\d\d$", m_s):
            continue
        clean.append(m_s.lower())
    return clean


def run_heuristic_diff(
    base_text: str, new_text: str, base_version_id: int, new_version_id: int
) -> list[SemanticDiffItemSchema]:
    """Deterministic, high-precision legal comparison with strict noise filtering."""
    base_clauses = parse_clauses_from_text(base_text)
    new_clauses = parse_clauses_from_text(new_text)

    changes: list[SemanticDiffItemSchema] = []

    for new_ref, new_content in new_clauses.items():
        if "preliminary" in new_ref.lower() or "short title" in new_ref.lower():
            continue

        base_content = base_clauses.get(new_ref)
        if not base_content:
            # Fuzzy match by core keywords (e.g. "DLG", "due diligence", "cooling-off")
            tokens = set(re.findall(r"\b[a-zA-Z]{4,}\b", new_ref.lower()))
            best_match = None
            max_overlap = 0
            for b_k, b_v in base_clauses.items():
                b_tokens = set(re.findall(r"\b[a-zA-Z]{4,}\b", b_k.lower()))
                overlap = len(tokens & b_tokens)
                if overlap > max_overlap and overlap >= 2:
                    max_overlap = overlap
                    best_match = b_v
            base_content = best_match

        # New Obligation / Requirement
        if not base_content:
            if any(term in new_content.lower() for term in ["shall submit", "shall report", "deadline", "by "]):
                changes.append(
                    SemanticDiffItemSchema(
                        change_category=ChangeCategory.REPORTING_REQUIREMENT,
                        modality_shift=ModalityShift.NEW_MANDATORY,
                        clause_reference=new_ref[:100],
                        title=f"Reporting Requirement in {new_ref[:60]}",
                        summary=f"New regulatory reporting or submission requirement: {new_content[:200]}...",
                        details={"type": "reporting_requirement", "entities": ["NBFCs", "LSPs"]},
                        new_text_span=new_content,
                        new_page=1,
                        confidence_score=0.92,
                    )
                )
            elif "shall" in new_content.lower() or "must" in new_content.lower():
                changes.append(
                    SemanticDiffItemSchema(
                        change_category=ChangeCategory.NEW_OBLIGATION,
                        modality_shift=ModalityShift.NEW_MANDATORY,
                        clause_reference=new_ref[:100],
                        title=f"New Obligation in {new_ref[:60]}",
                        summary=f"New statutory requirement introduced: {new_content[:200]}...",
                        details={"type": "new_obligation"},
                        new_text_span=new_content,
                        new_page=1,
                        confidence_score=0.90,
                    )
                )
            continue

        if base_content.strip() == new_content.strip():
            continue

        b_lower, n_lower = base_content.lower(), new_content.lower()

        # 1. Modality change: 'may' -> 'shall'
        if " may " in f" {b_lower} " and (" shall " in f" {n_lower} " or " mandate " in n_lower):
            changes.append(
                SemanticDiffItemSchema(
                    change_category=ChangeCategory.MODALITY_CHANGE,
                    modality_shift=ModalityShift.DISCRETIONARY_TO_MANDATORY,
                    clause_reference=new_ref[:100],
                    title=f"Discretionary Made Mandatory: {new_ref[:60]}",
                    summary="Requirement transitioned from discretionary guidance ('may') to mandatory compliance ('shall').",
                    details={"from": "may", "to": "shall"},
                    base_text_span=base_content,
                    base_page=1,
                    new_text_span=new_content,
                    new_page=1,
                    confidence_score=0.97,
                )
            )

        # 2. Negative Prohibition Introduced
        if ("shall not" in n_lower or "prohibited" in n_lower) and "shall not" not in b_lower:
            changes.append(
                SemanticDiffItemSchema(
                    change_category=ChangeCategory.PROHIBITED_ACTION,
                    modality_shift=ModalityShift.PROHIBITION,
                    clause_reference=new_ref[:100],
                    title=f"New Restriction / Prohibition in {new_ref[:60]}",
                    summary="Introduces explicit prohibition on entities or service providers.",
                    details={"prohibition": new_content[:200]},
                    base_text_span=base_content,
                    base_page=1,
                    new_text_span=new_content,
                    new_page=1,
                    confidence_score=0.97,
                )
            )

        # 3. Clean Threshold / Ratio Differences
        b_thresh = extract_regulatory_thresholds(base_content)
        n_thresh = extract_regulatory_thresholds(new_content)
        if b_thresh != n_thresh and b_thresh and n_thresh:
            changes.append(
                SemanticDiffItemSchema(
                    change_category=ChangeCategory.THRESHOLD_CHANGE,
                    modality_shift=ModalityShift.NEW_MANDATORY,
                    clause_reference=new_ref[:100],
                    title=f"Threshold Adjustment in {new_ref[:60]}",
                    summary=f"Compliance thresholds adjusted from [{', '.join(b_thresh)}] to [{', '.join(n_thresh)}].",
                    details={"old_thresholds": b_thresh, "new_thresholds": n_thresh},
                    base_text_span=base_content,
                    base_page=1,
                    new_text_span=new_content,
                    new_page=1,
                    confidence_score=0.95,
                )
            )

    return changes


def run_nemotron_diff(
    base_text: str, new_text: str, base_title: str, new_title: str
) -> tuple[list[SemanticDiffItemSchema], Optional[str]]:
    """Execute LLM comparison via NVIDIA Nemotron with explicit thinking toggle."""
    try:
        from openai import OpenAI

        client = OpenAI(
            base_url=settings.nvidia_base_url,
            api_key=settings.nvidia_api_key,
        )

        sanitized_base = sanitize_text(base_text)[:7000]
        sanitized_new = sanitize_text(new_text)[:7000]

        prompt = f"""You are Complyr's Semantic Differentiator Agent for Indian NBFC Regulations.
Compare the earlier RBI regulation (Version A) with the updated regulation (Version B).
Extract ONLY genuine changes in legal obligations:
- NEW_OBLIGATION (new duty)
- PROHIBITED_ACTION (new restriction / negative covenant)
- THRESHOLD_CHANGE (monetary limits, caps like 5% DLG, LTV, timeframes)
- MODALITY_CHANGE (discretionary 'may' -> mandatory 'shall')
- REPORTING_REQUIREMENT (new reports / CIMS submissions)

Output valid JSON only:
{{
  "changes": [
    {{
      "change_category": "NEW_OBLIGATION" | "PROHIBITED_ACTION" | "THRESHOLD_CHANGE" | "MODALITY_CHANGE" | "REPORTING_REQUIREMENT",
      "modality_shift": "DISCRETIONARY_TO_MANDATORY" | "NEW_MANDATORY" | "PROHIBITION" | "RELAXED" | "UNCHANGED",
      "clause_reference": "string",
      "title": "string",
      "summary": "plain English explanation",
      "details": {{ "parameter": "...", "old_value": "...", "new_value": "..." }},
      "base_text_span": "quote from Version A or null",
      "new_text_span": "quote from Version B",
      "confidence_score": 0.95,
      "requires_human_review": false
    }}
  ]
}}

=== VERSION A: {base_title} ===
{sanitized_base}

=== VERSION B: {new_title} ===
{sanitized_new}
"""

        response = client.chat.completions.create(
            model=settings.nemotron_model,
            messages=[
                {"role": "system", "content": "You are a precise Indian financial regulatory analyst. Output JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=4096,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )

        raw_content = response.choices[0].message.content or ""
        clean_json = raw_content.strip()
        if clean_json.startswith("```"):
            clean_json = re.sub(r"^```(?:json)?\s*", "", clean_json)
            clean_json = re.sub(r"\s*```$", "", clean_json)

        parsed = json.loads(clean_json)
        items_raw = parsed.get("changes", [])
        return [SemanticDiffItemSchema(**item) for item in items_raw], None
    except Exception as exc:
        logger.warning("NVIDIA Nemotron call failed: %s", exc)
        return [], str(exc)


def execute_semantic_diff(
    session: Session, base_version_id: int, new_version_id: int
) -> SemanticDiffJob:
    """Orchestrate the complete semantic diff workflow between two document versions."""
    base_ver = session.get(DocumentVersion, base_version_id)
    new_ver = session.get(DocumentVersion, new_version_id)

    if not base_ver or not new_ver:
        raise ValueError("One or both document versions not found in store.")

    base_text = base_ver.normalized_text
    new_text = new_ver.normalized_text

    model_label = settings.nemotron_model
    job = SemanticDiffJob(
        base_version_id=base_version_id,
        new_version_id=new_version_id,
        status="RUNNING",
        model_used=model_label,
    )
    session.add(job)
    session.flush()

    try:
        changes: list[SemanticDiffItemSchema] = []
        llm_err = None

        if settings.nvidia_api_key and settings.nvidia_api_key != "your_nvidia_api_key_here":
            changes, llm_err = run_nemotron_diff(
                base_text=base_text,
                new_text=new_text,
                base_title=base_ver.document.title if base_ver.document else "Base Version",
                new_title=new_ver.document.title if new_ver.document else "New Version",
            )

        if not changes:
            job.model_used = f"deterministic_heuristic_parser" + (f" (LLM: {llm_err})" if llm_err else "")
            changes = run_heuristic_diff(
                base_text=base_text,
                new_text=new_text,
                base_version_id=base_version_id,
                new_version_id=new_version_id,
            )

        for item in changes:
            base_start, base_end = 0, 0
            if item.base_text_span:
                base_start, base_end = find_char_offsets(base_text, item.base_text_span)

            new_start, new_end = find_char_offsets(new_text, item.new_text_span)

            b_start = item.base_char_start if item.base_char_start is not None else base_start
            b_end = item.base_char_end if item.base_char_end is not None else base_end
            n_start = item.new_char_start if item.new_char_start is not None else new_start
            n_end = item.new_char_end if item.new_char_end is not None else new_end

            db_item = SemanticDiffItem(
                job_id=job.id,
                change_category=item.change_category.value,
                modality_shift=item.modality_shift.value,
                clause_reference=item.clause_reference,
                title=item.title,
                summary=item.summary,
                details_json=json.dumps(item.details),
                base_page=item.base_page,
                base_char_start=b_start,
                base_char_end=b_end,
                base_text_span=item.base_text_span,
                new_page=item.new_page,
                new_char_start=n_start,
                new_char_end=n_end,
                new_text_span=item.new_text_span,
                confidence_score=item.confidence_score,
                requires_human_review=item.requires_human_review or item.confidence_score < 0.85,
            )
            session.add(db_item)

        job.status = "COMPLETED"
        job.total_changes_detected = len(changes)
        job.completed_at = now_utc()
        session.commit()
        return job

    except Exception as exc:
        session.rollback()
        job.status = "FAILED"
        job.error_message = str(exc)
        job.completed_at = now_utc()
        session.add(job)
        session.commit()
        raise
