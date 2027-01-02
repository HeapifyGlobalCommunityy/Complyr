"""Validate saved tenant facts and source-bound inputs for the real Graph B path.

Regulatory scope/metadata still comes from an explicit structured submission; this
module checks provenance and exact changed text, not the correctness of legal rules.
"""
from datetime import date
import math
from pathlib import Path
import sys


def agent_models():
    root = str(Path(__file__).resolve().parents[1] / "Applicability-Agent")
    if root not in sys.path:
        sys.path.insert(0, root)
    from compli_core.models.nbfc_profile import NBFCProfile
    from compli_core.models.regulation import RegulatoryDocument
    return NBFCProfile, RegulatoryDocument


def validate_profile(tenant_id: str, value: dict) -> dict:
    if not tenant_id or value.get("id") != tenant_id:
        raise PermissionError("tenant_id must match the saved NBFC profile boundary")
    model, _ = agent_models()
    profile = model.model_validate(value)
    if not profile.name.strip():
        raise ValueError("NBFC legal name is required")
    if profile.layer is not None and profile.layer not in {"NBFC-BL", "NBFC-ML", "NBFC-UL", "NBFC-TL"}:
        raise ValueError("NBFC layer must use the real agent's NBFC-BL/ML/UL/TL contract, or remain unknown")
    if profile.asset_size_cr is not None and (not math.isfinite(profile.asset_size_cr) or profile.asset_size_cr < 0):
        raise ValueError("NBFC asset_size_cr must be finite and nonnegative, or remain unknown")
    # Unknown facts remain unknown; the real agent routes incomplete profiles to review.
    return {**value, **profile.model_dump(mode="json")}


def validated_source(run: dict | None) -> tuple[dict, dict]:
    if not run or run.get("graph") != "regulatory" or run.get("tenant_id") not in (None, ""):
        raise KeyError("Published global regulatory workflow not found")
    state = run.get("result") or {}
    event = state.get("verified_change_event") or {}
    if run.get("status") != "COMPLETED" or not event:
        raise ValueError("Regulatory workflow has not published a verified change event")
    if event.get("workflow_id") != run.get("workflow_id"):
        raise ValueError("Published event workflow provenance does not match")
    if state.get("ingestion", {}).get("integration_mode") != "real_persisted":
        raise ValueError("Persisted assessment requires a real persisted regulatory workflow")
    if state.get("diff", {}).get("integration_mode") != "real_persisted":
        raise ValueError("Persisted assessment requires real semantic-diff output")
    verification = event.get("verification") or {}
    mode = verification.get("verification_mode")
    if verification.get("decision") != "VERIFIED" or mode not in {"full", "deterministic_only"}:
        raise ValueError("Regulatory event verification is missing or unsupported")
    if mode == "deterministic_only":
        decision = verification.get("human_decision") or {}
        if not decision.get("authenticated") or decision.get("decision") != "APPROVED":
            raise ValueError("Deterministic-only verification requires the existing human approval gate")
    document = state.get("ingestion", {}).get("document") or {}
    for key in ("document_id", "version_id", "content_hash", "artifact_ref"):
        if not event.get(key) or str(event[key]) != str(document.get(key)):
            raise ValueError(f"Published event does not match persisted document {key}")
    changes = event.get("changes") or []
    if not changes or any(not c.get("clause_id") or not c.get("citation") or
                          not c.get("new_text_span") or
                          str(c.get("document_id")) != str(event["version_id"]) for c in changes):
        raise ValueError("Published changes lack exact new text or version-bound citations; manual handling required")
    return event, document


def validate_regulation(value: dict, event: dict, document: dict) -> dict:
    _, model = agent_models()
    if set(value) - model.model_fields.keys():
        raise ValueError("Unknown regulatory fields; use the real RegulatoryDocument contract")
    regulation = model.model_validate(value)
    from compli_core.models.impact import BusinessArea
    from compli_core.models.regulation import ApplicabilityCriteria, RegulatoryClause

    scope_inputs = [value.get("document_scope_criteria") or {}]
    for clause in value.get("clauses", []):
        if set(clause) - RegulatoryClause.model_fields.keys():
            raise ValueError("Unknown regulatory clause fields")
        if "default_severity" not in clause:
            raise ValueError("Explicit clause default_severity is required")
        scope_inputs.append(clause.get("criteria") or {})
    for criteria in scope_inputs:
        if set(criteria) - ApplicabilityCriteria.model_fields.keys():
            raise ValueError("Unknown applicability criteria; refusing to silently discard scope rules")
        scope = ApplicabilityCriteria.model_validate(criteria)
        if scope.target_layers and set(scope.target_layers) - {"NBFC-BL", "NBFC-ML", "NBFC-UL", "NBFC-TL"}:
            raise ValueError("Scope target_layers must use the real agent's NBFC layer contract")
        if scope.deposit_status not in (None, "ALL", "DEPOSIT_TAKING_ONLY", "NON_DEPOSIT_ONLY"):
            raise ValueError("Unsupported scope deposit_status")
        for bound in (scope.min_asset_size_cr, scope.max_asset_size_cr):
            if bound is not None and (not math.isfinite(bound) or bound < 0):
                raise ValueError("Scope asset thresholds must be finite and nonnegative")
        if (scope.min_asset_size_cr is not None and scope.max_asset_size_cr is not None and
                scope.min_asset_size_cr > scope.max_asset_size_cr):
            raise ValueError("Scope minimum asset size exceeds maximum")
    for field in ("id", "circular_number", "title", "summary", "source_url"):
        if not getattr(regulation, field) or not getattr(regulation, field).strip():
            raise ValueError(f"Explicit regulatory {field} is required; no placeholder is generated")
    for field in ("issue_date", "effective_date"):
        if date.fromisoformat(getattr(regulation, field)).isoformat() != getattr(regulation, field):
            raise ValueError(f"Regulatory {field} must use YYYY-MM-DD")
    if "document_scope_criteria" not in value or any("criteria" not in clause for clause in value.get("clauses", [])):
        raise ValueError("Explicit document and clause scope criteria are required; empty criteria explicitly means all")
    for clause in regulation.clauses:
        if not clause.affected_business_areas or any(area not in {a.value for a in BusinessArea}
                                                  for area in clause.affected_business_areas):
            raise ValueError("Explicit supported affected_business_areas are required for each clause")
        if clause.default_severity not in {"LOW", "MEDIUM", "HIGH"}:
            raise ValueError("Explicit clause severity must be LOW, MEDIUM or HIGH")
    if regulation.id != str(event["document_id"]):
        raise ValueError("Regulation id must match the published corpus document_id")
    if regulation.title != document.get("title") or regulation.source_url != document.get("source_url"):
        raise ValueError("Regulatory title/source_url must match the persisted document")
    if document.get("publication_date") and regulation.issue_date != document["publication_date"]:
        raise ValueError("Regulatory issue_date must match the persisted publication_date")
    expected = {(c["clause_id"], c["new_text_span"]) for c in event["changes"]}
    submitted = {(c.clause_id, c.text) for c in regulation.clauses}
    if not submitted or submitted != expected or len(submitted) != len(regulation.clauses):
        raise ValueError("Regulatory clauses must exactly cover published changed clause IDs and text, without duplicates")
    return regulation.model_dump(mode="json")
