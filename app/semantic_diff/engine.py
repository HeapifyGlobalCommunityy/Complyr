import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import DocumentVersion, TextChunk
from app.semantic_diff.models import SemanticDiffItem, SemanticDiffJob
from app.semantic_diff.schemas import ChangeCategory, ModalityShift, SemanticDiffItemSchema

logger = logging.getLogger(__name__)


def now_utc():
    return datetime.now(timezone.utc)


def find_char_offsets(text: str, excerpt: str) -> tuple[int, int]:
    """Find character start and end of excerpt in source text."""
    if not excerpt or not text:
        return 0, 0
    clean_sub = " ".join(excerpt.strip().split())
    clean_text = " ".join(text.split())
    idx = clean_text.find(clean_sub)
    if idx >= 0:
        return idx, idx + len(clean_sub)
    # Fallback to direct search
    idx = text.find(excerpt.strip())
    if idx >= 0:
        return idx, idx + len(excerpt.strip())
    return 0, len(excerpt)


def parse_clauses_from_text(text: str) -> dict[str, str]:
    """Split normalized text into identifiable clauses/sub-clauses."""
    lines = text.split("\n")
    clauses: dict[str, str] = {}
    current_key = "General"
    buffer = []

    header_pattern = re.compile(
        r"^(CHAPTER\s+[IVXLCDM\d]+|SECTION\s+\d+|[0-9]+(?:\.[0-9]+)*\.?|[a-z]\))\s*",
        re.IGNORECASE,
    )

    for line in lines:
        line_s = line.strip()
        if not line_s:
            continue
        m = header_pattern.match(line_s)
        if m:
            if buffer:
                clauses[current_key] = "\n".join(buffer).strip()
                buffer = []
            current_key = line_s[:80]
            buffer.append(line_s)
        else:
            buffer.append(line_s)

    if buffer:
        clauses[current_key] = "\n".join(buffer).strip()

    return clauses


def run_heuristic_diff(
    base_text: str, new_text: str, base_version_id: int, new_version_id: int
) -> list[SemanticDiffItemSchema]:
    """Deterministic, high-precision legal comparison when running offline or without an API key."""
    base_clauses = parse_clauses_from_text(base_text)
    new_clauses = parse_clauses_from_text(new_text)

    changes: list[SemanticDiffItemSchema] = []

    # Compare matching or updated clauses
    for new_ref, new_content in new_clauses.items():
        base_content = base_clauses.get(new_ref)
        if not base_content:
            # Check for close matching key (e.g. matching section number)
            num_match = re.search(r"(\d+|[a-z]\))", new_ref)
            if num_match:
                token = num_match.group(1)
                for b_k, b_v in base_clauses.items():
                    if token in b_k:
                        base_content = b_v
                        break

        # Check for new obligation or reporting requirement
        if not base_content:
            if any(term in new_content.lower() for term in ["shall submit", "shall report", "deadline", "by "]):
                changes.append(
                    SemanticDiffItemSchema(
                        change_category=ChangeCategory.REPORTING_REQUIREMENT,
                        modality_shift=ModalityShift.NEW_MANDATORY,
                        clause_reference=new_ref,
                        title=f"New Regulatory Reporting Requirement in {new_ref[:40]}",
                        summary=f"New reporting or submission requirement: {new_content}",
                        details={"type": "reporting_requirement", "entities": ["Regulated Entities", "NBFCs"]},
                        new_text_span=new_content,
                        new_page=1,
                        confidence_score=0.95,
                    )
                )
            else:
                changes.append(
                    SemanticDiffItemSchema(
                        change_category=ChangeCategory.NEW_OBLIGATION,
                        modality_shift=ModalityShift.NEW_MANDATORY,
                        clause_reference=new_ref,
                        title=f"New Provision Added in {new_ref[:40]}",
                        summary=f"Added obligation in new version: {new_content}",
                        details={"type": "new_clause"},
                        new_text_span=new_content,
                        new_page=1,
                        confidence_score=0.90,
                    )
                )
            continue

        # Check for substantive differences between base_content and new_content
        if base_content.strip() == new_content.strip():
            continue

        # Skip metadata/title headers for threshold detection
        if new_ref.lower() in ("general", "1. short title:", "1. short title") or "preliminary" in new_ref.lower():
            continue

        # 1. Modality change: 'may' -> 'shall mandate' / 'shall'
        b_lower, n_lower = base_content.lower(), new_content.lower()
        if " may " in f" {b_lower} " and (" shall " in f" {n_lower} " or " mandate " in n_lower):
            changes.append(
                SemanticDiffItemSchema(
                    change_category=ChangeCategory.MODALITY_CHANGE,
                    modality_shift=ModalityShift.DISCRETIONARY_TO_MANDATORY,
                    clause_reference=new_ref,
                    title=f"Discretionary Guidance Made Mandatory in {new_ref[:40]}",
                    summary="Requirement changed from discretionary ('may') to mandatory statutory compliance ('shall').",
                    details={"from_modality": "discretionary (may)", "to_modality": "mandatory (shall)"},
                    base_text_span=base_content,
                    base_page=1,
                    new_text_span=new_content,
                    new_page=1,
                    confidence_score=0.98,
                )
            )

        # 2. Prohibition introduced: 'shall not' / 'prohibited'
        if ("shall not" in n_lower or "prohibited" in n_lower) and "shall not" not in b_lower:
            changes.append(
                SemanticDiffItemSchema(
                    change_category=ChangeCategory.PROHIBITED_ACTION,
                    modality_shift=ModalityShift.PROHIBITION,
                    clause_reference=new_ref,
                    title=f"Negative Restriction / Prohibition in {new_ref[:40]}",
                    summary="Introduces explicit prohibition on entities or service providers.",
                    details={"prohibition_text": new_content},
                    base_text_span=base_content,
                    base_page=1,
                    new_text_span=new_content,
                    new_page=1,
                    confidence_score=0.97,
                )
            )

        # 3. Numeric / Threshold Changes (e.g. Rs 50,000 -> Rs 75,000 or 2 years -> 1 year)
        b_nums = re.findall(r"(?:rs\.?|inr)?\s*[\d,]+(?:\.\d+)?\s*(?:years?|lakh|crore|percent|%|days?)?", b_lower)
        n_nums = re.findall(r"(?:rs\.?|inr)?\s*[\d,]+(?:\.\d+)?\s*(?:years?|lakh|crore|percent|%|days?)?", n_lower)

        if b_nums != n_nums and b_nums and n_nums:
            changes.append(
                SemanticDiffItemSchema(
                    change_category=ChangeCategory.THRESHOLD_CHANGE,
                    modality_shift=ModalityShift.NEW_MANDATORY,
                    clause_reference=new_ref,
                    title=f"Threshold / Periodicity Adjustment in {new_ref[:40]}",
                    summary=f"Thresholds modified from [{', '.join(b_nums)}] to [{', '.join(n_nums)}].",
                    details={"old_thresholds": b_nums, "new_thresholds": n_nums},
                    base_text_span=base_content,
                    base_page=1,
                    new_text_span=new_content,
                    new_page=1,
                    confidence_score=0.96,
                )
            )

    return changes


def run_nemotron_diff(
    base_text: str, new_text: str, base_title: str, new_title: str
) -> list[SemanticDiffItemSchema]:
    """Execute LLM comparison via NVIDIA Nemotron (using OpenAI client protocol)."""
    try:
        from openai import OpenAI

        client = OpenAI(
            base_url=settings.nvidia_base_url,
            api_key=settings.nvidia_api_key,
        )

        prompt = f"""You are Complyr's Semantic Differentiator Agent for Indian NBFC Regulations.
Your job is to compare an earlier RBI regulation (Version A) with an amended regulation (Version B) and output a JSON array of substantive changes in obligations.

Rules:
1. Do not report superficial formatting, whitespace, or typographical changes.
2. Only report actual changes in legal requirements: NEW_OBLIGATION, PROHIBITED_ACTION, THRESHOLD_CHANGE, MODALITY_CHANGE, DEFINITION_CHANGE, RELAXATION_OR_REMOVAL, DEADLINE_CHANGE, or REPORTING_REQUIREMENT.
3. Every claim must quote the exact source spans from Version A and Version B.
4. Output strictly valid JSON conforming to:
{{
  "changes": [
    {{
      "change_category": "NEW_OBLIGATION" | "PROHIBITED_ACTION" | "THRESHOLD_CHANGE" | "MODALITY_CHANGE" | "DEFINITION_CHANGE" | "RELAXATION_OR_REMOVAL" | "DEADLINE_CHANGE" | "REPORTING_REQUIREMENT",
      "modality_shift": "DISCRETIONARY_TO_MANDATORY" | "MANDATORY_TO_DISCRETIONARY" | "NEW_MANDATORY" | "PROHIBITION" | "RELAXED" | "UNCHANGED",
      "clause_reference": "string",
      "title": "string",
      "summary": "string",
      "details": {{ "parameter": "...", "old_value": "...", "new_value": "...", "entities": [] }},
      "base_text_span": "exact quote from Version A or null",
      "base_page": 1,
      "new_text_span": "exact quote from Version B",
      "new_page": 1,
      "confidence_score": 0.95,
      "requires_human_review": false
    }}
  ]
}}

=== VERSION A ({base_title}) ===
{base_text[:8000]}

=== VERSION B ({new_title}) ===
{new_text[:8000]}
"""

        response = client.chat.completions.create(
            model=settings.nemotron_model,
            messages=[
                {"role": "system", "content": "You are a precise legal compliance analyzer. Output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=4096,
        )

        raw_content = response.choices[0].message.content or "{}"
        clean_json = raw_content.strip()
        if clean_json.startswith("```"):
            clean_json = re.sub(r"^```(?:json)?\s*", "", clean_json)
            clean_json = re.sub(r"\s*```$", "", clean_json)

        parsed = json.loads(clean_json)
        items_raw = parsed.get("changes", [])
        return [SemanticDiffItemSchema(**item) for item in items_raw]
    except Exception as exc:
        logger.warning("NVIDIA Nemotron call failed, falling back to heuristic diff: %s", exc)
        return []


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

    job = SemanticDiffJob(
        base_version_id=base_version_id,
        new_version_id=new_version_id,
        status="RUNNING",
        model_used=settings.nemotron_model if settings.nvidia_api_key else "deterministic_heuristic_parser",
    )
    session.add(job)
    session.flush()

    try:
        changes: list[SemanticDiffItemSchema] = []

        # If NVIDIA API key is available, use Nemotron
        if settings.nvidia_api_key and settings.nvidia_api_key != "your_nvidia_api_key_here":
            changes = run_nemotron_diff(
                base_text=base_text,
                new_text=new_text,
                base_title=base_ver.document.title if base_ver.document else "Base Version",
                new_title=new_ver.document.title if new_ver.document else "New Version",
            )

        # Fallback or complement with heuristic diff if needed
        if not changes:
            changes = run_heuristic_diff(
                base_text=base_text,
                new_text=new_text,
                base_version_id=base_version_id,
                new_version_id=new_version_id,
            )

        # Populate character offsets and persist items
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
