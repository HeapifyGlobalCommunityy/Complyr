"""PostgreSQL persistence layer for Remediation Plans, Decisions, Actions, and Evidence."""
from __future__ import annotations

import hashlib
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse
from urllib.request import url2pathname

from sqlalchemy import asc, desc, select

try:
    from app.audit_vault import AuditVaultService
    from app.db import SessionLocal, set_tenant_context
    from app.models import (
        AuditEvidenceEntry,
        AuditEvidencePack,
        RemediationActionRecord,
        RemediationDecisionRecord,
        RemediationPlanRecord,
        RemediationResolutionEvidenceRecord,
    )
except ImportError:  # pragma: no cover - allows isolated unit tests without alembic/psycopg
    AuditVaultService = None  # type: ignore[assignment,misc]
    SessionLocal = None  # type: ignore[assignment]
    set_tenant_context = None  # type: ignore[assignment]
    AuditEvidenceEntry = None  # type: ignore[assignment,misc]
    AuditEvidencePack = None  # type: ignore[assignment,misc]
    RemediationActionRecord = None  # type: ignore[assignment,misc]
    RemediationDecisionRecord = None  # type: ignore[assignment,misc]
    RemediationPlanRecord = None  # type: ignore[assignment,misc]
    RemediationResolutionEvidenceRecord = None  # type: ignore[assignment,misc]

try:
    from verifier_agent.verifier.deterministic import check_evidence
except ImportError:  # pragma: no cover
    check_evidence = None  # type: ignore[assignment]


_VAULT_TX_LOCK = threading.Lock()


class _TxBoundSession:
    """Adapts an active SQLAlchemy Session for single-transaction AuditVaultService calls."""

    def __init__(self, inner: Any):
        self._inner = inner

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def commit(self) -> None:
        self._inner.flush()

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _vault_in_session(session: Any) -> AuditVaultService:
    if AuditVaultService is None or AuditEvidenceEntry is None:
        raise RuntimeError("AuditVaultService is unavailable.")
    return AuditVaultService(session_factory=lambda: _TxBoundSession(session))


def _require_db():
    if SessionLocal is None or RemediationPlanRecord is None or RemediationDecisionRecord is None:
        raise RuntimeError(
            "PostgreSQL persistence is unavailable (app.db / app.models could not be imported)."
        )


def _require_action_db():
    _require_db()
    if RemediationActionRecord is None or RemediationResolutionEvidenceRecord is None:
        raise RuntimeError(
            "Remediation action/evidence persistence is unavailable (app.models could not be imported)."
        )


try:
    from .schemas import (
        ActionStatus,
        EvidenceVerificationVerdict,
        RemediationAction,
        RemediationClosureResult,
        RemediationPlan,
        RemediationResolutionEvidence,
        ResolutionEvidenceInput,
        ReviewDecision,
        ReviewStatus,
    )
except ImportError:
    from schemas import (
        ActionStatus,
        EvidenceVerificationVerdict,
        RemediationAction,
        RemediationClosureResult,
        RemediationPlan,
        RemediationResolutionEvidence,
        ResolutionEvidenceInput,
        ReviewDecision,
        ReviewStatus,
    )


_ALLOWED_ACTION_TRANSITIONS: dict[ActionStatus, frozenset[ActionStatus]] = {
    ActionStatus.OPEN: frozenset({
        ActionStatus.OPEN,
        ActionStatus.IN_PROGRESS,
        ActionStatus.RESOLVED,
        ActionStatus.WAIVED,
    }),
    ActionStatus.IN_PROGRESS: frozenset({
        ActionStatus.IN_PROGRESS,
        ActionStatus.OPEN,
        ActionStatus.RESOLVED,
        ActionStatus.WAIVED,
    }),
    ActionStatus.RESOLVED: frozenset({
        ActionStatus.RESOLVED,
        ActionStatus.IN_PROGRESS,
        ActionStatus.VERIFIED,
        ActionStatus.WAIVED,
    }),
    ActionStatus.VERIFIED: frozenset({ActionStatus.VERIFIED}),
    ActionStatus.WAIVED: frozenset({
        ActionStatus.WAIVED,
        ActionStatus.OPEN,
        ActionStatus.IN_PROGRESS,
    }),
}


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _require_non_blank(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _parse_due_date(raw: Optional[str]) -> Optional[date]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


def _action_record_to_schema(row: RemediationActionRecord) -> RemediationAction:
    return RemediationAction(
        action_id=row.action_id,
        remediation_id=row.remediation_id,
        tenant_id=row.tenant_id,
        artifact_type=row.artifact_type,
        artifact_key=row.artifact_key,
        title=row.title,
        owner_role=row.owner_role,
        status=ActionStatus(row.status),
        external_ref=row.external_ref,
        due_date=row.due_date,
        created_at=_normalize_utc(row.created_at),
        updated_at=_normalize_utc(row.updated_at),
    )


def _evidence_record_to_schema(
    row: RemediationResolutionEvidenceRecord,
) -> RemediationResolutionEvidence:
    return RemediationResolutionEvidence(
        evidence_id=row.evidence_id,
        remediation_id=row.remediation_id,
        action_id=row.action_id,
        tenant_id=row.tenant_id,
        evidence_type=row.evidence_type,
        description=row.description,
        artifact_ref=row.artifact_ref,
        artifact_sha256=row.artifact_sha256,
        submitted_by=row.submitted_by,
        submitted_at=_normalize_utc(row.submitted_at),
        verification_verdict=EvidenceVerificationVerdict(row.verification_verdict),
        verification_issues=list(row.verification_issues or []),
        vault_entry_id=row.vault_entry_id,
    )


def _extract_plan_action_specs(plan: RemediationPlan) -> list[dict]:
    """Build deterministic action definitions from existing artifacts in a RemediationPlan."""
    specs: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()

    def _add(
        artifact_type: str,
        artifact_key: str,
        title: str,
        owner_role: Optional[str] = None,
        due_date: Optional[date] = None,
    ) -> None:
        key_pair = (artifact_type, artifact_key[:200])
        if key_pair in seen_keys:
            return
        seen_keys.add(key_pair)
        specs.append({
            "artifact_type": artifact_type,
            "artifact_key": artifact_key[:200],
            "title": title[:500],
            "owner_role": owner_role[:100] if owner_role else None,
            "due_date": due_date,
        })

    for idx, redline in enumerate(plan.policy_redlines, start=1):
        _add(
            "policy_redline",
            f"redline:{idx}:{redline.document_target}#{redline.target_clause_ref}",
            f"Policy Redline: {redline.document_target} ({redline.target_clause_ref})",
        )

    for control in plan.control_specifications:
        _add(
            "control",
            control.control_id,
            control.title,
            owner_role=control.owner_role,
        )

    for ticket in plan.tickets:
        _add(
            "ticket",
            ticket.ticket_id,
            ticket.title,
            owner_role=ticket.assignee_role,
            due_date=_parse_due_date(ticket.suggested_deadline),
        )

    for test_case in plan.test_cases:
        _add(
            "test_case",
            test_case.test_id,
            test_case.title,
        )

    for idx, vendor_item in enumerate(plan.vendor_items, start=1):
        _add(
            "vendor_item",
            f"vendor:{idx}:{vendor_item.vendor_target}#{vendor_item.requirement_topic}",
            f"Vendor Attestation: {vendor_item.vendor_target} - {vendor_item.requirement_topic}",
        )

    return specs


def save_plan(plan: RemediationPlan, tenant_id: str) -> RemediationPlan:
    """Insert or update a RemediationPlan in PostgreSQL within the caller's tenant."""
    _require_db()
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    plan_dict = plan.model_dump(mode="json")
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        existing = session.scalar(
            select(RemediationPlanRecord).where(
                RemediationPlanRecord.remediation_id == plan.remediation_id,
                RemediationPlanRecord.tenant_id == clean_tenant_id,
            )
        )
        if existing is None:
            owner_tenant = session.scalar(
                select(RemediationPlanRecord.tenant_id).where(
                    RemediationPlanRecord.remediation_id == plan.remediation_id
                )
            )
            if owner_tenant is not None:
                raise PermissionError("Remediation plan belongs to another tenant")
            rec = RemediationPlanRecord(
                remediation_id=plan.remediation_id,
                impact_id=plan.impact_id,
                tenant_id=clean_tenant_id,
                review_status=plan.review_status.value,
                human_review_required=plan.human_review_required,
                audit_hash=plan.audit_hash,
                plan_json=plan_dict,
                created_at=now,
                updated_at=now,
            )
            session.add(rec)
        else:
            existing.review_status = plan.review_status.value
            existing.human_review_required = plan.human_review_required
            existing.audit_hash = plan.audit_hash
            existing.plan_json = plan_dict
            existing.updated_at = now
        session.commit()
    return plan


def get_plan(plan_id: str, tenant_id: str) -> Optional[RemediationPlan]:
    """Load a RemediationPlan only within the authenticated tenant boundary."""
    _require_db()
    clean_plan_id = _require_non_blank(plan_id, "plan_id")
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        rec = session.scalar(
            select(RemediationPlanRecord).where(
                RemediationPlanRecord.remediation_id == clean_plan_id,
                RemediationPlanRecord.tenant_id == clean_tenant_id,
            )
        )
        if rec is None:
            return None
        return RemediationPlan.model_validate(rec.plan_json)


def list_plans(
    tenant_id: str,
    *,
    review_status: Optional[ReviewStatus | str] = None,
    limit: int = 50,
) -> list[RemediationPlan]:
    """List remediation plans scoped strictly to the specified tenant."""
    _require_db()
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    if limit < 1:
        raise ValueError("limit must be at least 1")
    status_filter = ReviewStatus(review_status).value if review_status is not None else None

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        stmt = select(RemediationPlanRecord).where(
            RemediationPlanRecord.tenant_id == clean_tenant_id
        )
        if status_filter is not None:
            stmt = stmt.where(RemediationPlanRecord.review_status == status_filter)
        stmt = (
            stmt.order_by(
                desc(RemediationPlanRecord.updated_at),
                asc(RemediationPlanRecord.remediation_id),
            )
            .limit(limit)
        )
        rows = session.scalars(stmt).all()
        return [RemediationPlan.model_validate(row.plan_json) for row in rows]



def record_human_decision_transactionally(
    plan_id: str,
    tenant_id: str,
    review_engine: Any,
    reviewer_name: str,
    reviewer_role: str,
    decision: ReviewStatus,
    comments: str,
) -> Optional[RemediationPlan]:
    """Persist a human decision against the latest locked plan."""
    _require_db()
    tenant_id = _require_non_blank(tenant_id, "tenant_id")
    plan_id = _require_non_blank(plan_id, "plan_id")

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, tenant_id)

        rec = session.scalar(
            select(RemediationPlanRecord)
            .where(
                RemediationPlanRecord.remediation_id == plan_id,
                RemediationPlanRecord.tenant_id == tenant_id,
            )
            .with_for_update()
        )

        if rec is None:
            return None

        updated_plan = review_engine.record_decision(
            plan=RemediationPlan.model_validate(rec.plan_json),
            reviewer_name=reviewer_name,
            reviewer_role=reviewer_role,
            decision=decision,
            comments=comments,
        )

        latest_decision = updated_plan.review_decisions[-1]

        if decision == ReviewStatus.CHANGES_REQUESTED:
            updated_plan = review_engine.apply_revision(
                updated_plan, reviewer_role=reviewer_role, comments=comments
            )

        rec.review_status = updated_plan.review_status.value
        rec.human_review_required = updated_plan.human_review_required
        rec.audit_hash = updated_plan.audit_hash
        rec.plan_json = updated_plan.model_dump(mode="json")
        rec.updated_at = datetime.now(timezone.utc)

        session.add(RemediationDecisionRecord(
            decision_id=latest_decision.decision_id,
            remediation_id=plan_id,
            reviewer_name=latest_decision.reviewer_name,
            reviewer_role=latest_decision.reviewer_role,
            decision=latest_decision.decision.value,
            comments=latest_decision.comments,
            signature_hash=latest_decision.signature_hash,
            timestamp=latest_decision.timestamp,
        ))

        session.commit()
        return updated_plan


def record_decision_in_db(
    plan: RemediationPlan,
    decision: ReviewDecision,
    tenant_id: str,
) -> RemediationPlan:
    """Persist a ReviewDecisionRecord and update the parent RemediationPlanRecord."""
    _require_db()
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    now = datetime.now(timezone.utc)
    plan_dict = plan.model_dump(mode="json")
    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        rec = session.scalar(
            select(RemediationPlanRecord).where(
                RemediationPlanRecord.remediation_id == plan.remediation_id,
                RemediationPlanRecord.tenant_id == clean_tenant_id,
            )
        )
        if rec is None:
            owner_tenant = session.scalar(
                select(RemediationPlanRecord.tenant_id).where(
                    RemediationPlanRecord.remediation_id == plan.remediation_id
                )
            )
            if owner_tenant is not None:
                raise PermissionError("Remediation plan belongs to another tenant")
            rec = RemediationPlanRecord(
                remediation_id=plan.remediation_id,
                impact_id=plan.impact_id,
                tenant_id=clean_tenant_id,
                review_status=plan.review_status.value,
                human_review_required=plan.human_review_required,
                audit_hash=plan.audit_hash,
                plan_json=plan_dict,
                created_at=now,
                updated_at=now,
            )
            session.add(rec)
        else:
            rec.review_status = plan.review_status.value
            rec.human_review_required = plan.human_review_required
            rec.audit_hash = plan.audit_hash
            rec.plan_json = plan_dict
            rec.updated_at = now

        existing_dec = session.scalar(
            select(RemediationDecisionRecord).where(
                RemediationDecisionRecord.decision_id == decision.decision_id
            )
        )
        if existing_dec is None:
            session.add(
                RemediationDecisionRecord(
                    decision_id=decision.decision_id,
                    remediation_id=plan.remediation_id,
                    reviewer_name=decision.reviewer_name,
                    reviewer_role=decision.reviewer_role,
                    decision=decision.decision.value,
                    comments=decision.comments,
                    signature_hash=decision.signature_hash,
                    timestamp=decision.timestamp,
                )
            )
        elif existing_dec.remediation_id != plan.remediation_id:
            raise PermissionError("Decision ID belongs to a different remediation plan.")
        session.commit()
    return plan


def create_actions_for_plan(
    plan_id: str,
    tenant_id: str,
) -> list[RemediationAction]:
    """Dispatch an APPROVED plan into trackable RemediationActionRecords atomically.

    Idempotent on already-DISPATCHED plans so repeated dispatch never creates duplicate actions.
    """
    _require_action_db()
    clean_plan_id = _require_non_blank(plan_id, "plan_id")
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    now = datetime.now(timezone.utc)

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        try:
            plan_rec = session.scalar(
                select(RemediationPlanRecord).where(
                    RemediationPlanRecord.remediation_id == clean_plan_id,
                    RemediationPlanRecord.tenant_id == clean_tenant_id,
                )
            )
            if plan_rec is None:
                raise LookupError(f"Plan '{clean_plan_id}' not found.")

            if plan_rec.review_status not in (
                ReviewStatus.APPROVED.value,
                ReviewStatus.DISPATCHED.value,
            ):
                raise ValueError(
                    f"Plan '{clean_plan_id}' is in status '{plan_rec.review_status}' and must be APPROVED before dispatch."
                )

            plan = RemediationPlan.model_validate(plan_rec.plan_json)
            existing_rows = session.scalars(
                select(RemediationActionRecord)
                .where(
                    RemediationActionRecord.remediation_id == clean_plan_id,
                    RemediationActionRecord.tenant_id == clean_tenant_id,
                )
                .order_by(asc(RemediationActionRecord.created_at), asc(RemediationActionRecord.action_id))
            ).all()
            existing_by_key = {
                (row.artifact_type, row.artifact_key): row for row in existing_rows
            }

            created_rows: list[RemediationActionRecord] = []
            for spec in _extract_plan_action_specs(plan):
                key_pair = (spec["artifact_type"], spec["artifact_key"])
                if key_pair in existing_by_key:
                    continue
                action_row = RemediationActionRecord(
                    action_id=f"ACT-{uuid.uuid4().hex[:12].upper()}",
                    remediation_id=clean_plan_id,
                    tenant_id=clean_tenant_id,
                    artifact_type=spec["artifact_type"],
                    artifact_key=spec["artifact_key"],
                    title=spec["title"],
                    owner_role=spec["owner_role"],
                    status=ActionStatus.OPEN.value,
                    external_ref=None,
                    due_date=spec["due_date"],
                    created_at=now,
                    updated_at=now,
                )
                session.add(action_row)
                created_rows.append(action_row)

            session.flush()

            if plan_rec.review_status != ReviewStatus.DISPATCHED.value:
                plan.review_status = ReviewStatus.DISPATCHED
                plan_rec.review_status = ReviewStatus.DISPATCHED.value
                plan_rec.plan_json = plan.model_dump(mode="json")
                plan_rec.updated_at = now

            all_rows = session.scalars(
                select(RemediationActionRecord)
                .where(
                    RemediationActionRecord.remediation_id == clean_plan_id,
                    RemediationActionRecord.tenant_id == clean_tenant_id,
                )
                .order_by(asc(RemediationActionRecord.created_at), asc(RemediationActionRecord.action_id))
            ).all()
            result = [_action_record_to_schema(row) for row in all_rows]
            session.commit()
            return result
        except Exception:
            session.rollback()
            raise


def get_actions(
    plan_id: str,
    tenant_id: str,
) -> list[RemediationAction]:
    """Retrieve all remediation actions for a tenant-scoped plan."""
    _require_action_db()
    clean_plan_id = _require_non_blank(plan_id, "plan_id")
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        plan_rec = session.scalar(
            select(RemediationPlanRecord).where(
                RemediationPlanRecord.remediation_id == clean_plan_id,
                RemediationPlanRecord.tenant_id == clean_tenant_id,
            )
        )
        if plan_rec is None:
            raise LookupError(f"Plan '{clean_plan_id}' not found.")

        rows = session.scalars(
            select(RemediationActionRecord)
            .where(
                RemediationActionRecord.remediation_id == clean_plan_id,
                RemediationActionRecord.tenant_id == clean_tenant_id,
            )
            .order_by(asc(RemediationActionRecord.created_at), asc(RemediationActionRecord.action_id))
        ).all()
        return [_action_record_to_schema(row) for row in rows]


def update_action_status(
    action_id: str,
    new_status: ActionStatus | str,
    tenant_id: str,
    *,
    plan_id: Optional[str] = None,
    external_ref: Optional[str] = None,
) -> RemediationAction:
    """Validate and update the status of a tenant-scoped remediation action."""
    _require_action_db()
    clean_action_id = _require_non_blank(action_id, "action_id")
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    clean_plan_id = _require_non_blank(plan_id, "plan_id") if plan_id is not None else None
    target_status = ActionStatus(new_status)
    now = datetime.now(timezone.utc)

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        try:
            action_row = session.scalar(
                select(RemediationActionRecord).where(
                    RemediationActionRecord.action_id == clean_action_id,
                    RemediationActionRecord.tenant_id == clean_tenant_id,
                )
            )
            if action_row is None:
                raise LookupError(f"Action '{clean_action_id}' not found.")
            if clean_plan_id is not None and action_row.remediation_id != clean_plan_id:
                target_plan = session.scalar(
                    select(RemediationPlanRecord).where(
                        RemediationPlanRecord.remediation_id == clean_plan_id,
                        RemediationPlanRecord.tenant_id == clean_tenant_id,
                    )
                )
                if target_plan is None:
                    raise LookupError(f"Plan '{clean_plan_id}' not found.")
                raise ValueError(
                    f"Action '{clean_action_id}' does not belong to plan '{clean_plan_id}'."
                )

            parent_plan = session.scalar(
                select(RemediationPlanRecord).where(
                    RemediationPlanRecord.remediation_id == action_row.remediation_id,
                    RemediationPlanRecord.tenant_id == clean_tenant_id,
                )
            )
            if parent_plan is not None and parent_plan.review_status == ReviewStatus.CLOSED.value:
                raise ValueError(
                    f"Plan '{action_row.remediation_id}' is CLOSED; action '{clean_action_id}' is immutable."
                )

            current_status = ActionStatus(action_row.status)
            allowed = _ALLOWED_ACTION_TRANSITIONS.get(current_status, frozenset())
            if target_status not in allowed:
                raise ValueError(
                    f"Invalid action status transition from '{current_status.value}' to '{target_status.value}'."
                )

            action_row.status = target_status.value
            if external_ref is not None:
                cleaned_ref = external_ref.strip()
                action_row.external_ref = cleaned_ref or None
            action_row.updated_at = now

            result = _action_record_to_schema(action_row)
            session.commit()
            return result
        except Exception:
            session.rollback()
            raise


def save_resolution_evidence(
    plan_id: str,
    evidence_input: ResolutionEvidenceInput | dict,
    tenant_id: str,
    *,
    vault_entry_id: Optional[str] = None,
) -> RemediationResolutionEvidence:
    """Validate plan, action, and optional vault entry atomically, then persist evidence."""
    _require_action_db()
    clean_plan_id = _require_non_blank(plan_id, "plan_id")
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    clean_vault_id = (
        _require_non_blank(vault_entry_id, "vault_entry_id")
        if vault_entry_id is not None
        else None
    )
    payload = (
        evidence_input
        if isinstance(evidence_input, ResolutionEvidenceInput)
        else ResolutionEvidenceInput.model_validate(evidence_input)
    )

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        try:
            plan_rec = session.scalar(
                select(RemediationPlanRecord).where(
                    RemediationPlanRecord.remediation_id == clean_plan_id,
                    RemediationPlanRecord.tenant_id == clean_tenant_id,
                )
            )
            if plan_rec is None:
                raise LookupError(f"Plan '{clean_plan_id}' not found.")
            if plan_rec.review_status not in (
                ReviewStatus.APPROVED.value,
                ReviewStatus.DISPATCHED.value,
            ):
                raise ValueError(
                    f"Plan '{clean_plan_id}' is in status '{plan_rec.review_status}' and cannot accept resolution evidence."
                )

            action_rec = session.scalar(
                select(RemediationActionRecord).where(
                    RemediationActionRecord.action_id == payload.action_id,
                    RemediationActionRecord.tenant_id == clean_tenant_id,
                )
            )
            if action_rec is None:
                raise LookupError(f"Action '{payload.action_id}' not found.")
            if action_rec.remediation_id != clean_plan_id:
                raise ValueError(
                    f"Action '{payload.action_id}' does not belong to plan '{clean_plan_id}'."
                )

            if clean_vault_id is not None:
                if AuditEvidenceEntry is None:
                    raise RuntimeError("AuditEvidenceEntry model is unavailable.")
                vault_rec = session.scalar(
                    select(AuditEvidenceEntry).where(
                        AuditEvidenceEntry.entry_id == clean_vault_id,
                        AuditEvidenceEntry.tenant_id == clean_tenant_id,
                    )
                )
                if vault_rec is None:
                    raise LookupError(f"Audit vault entry '{clean_vault_id}' not found.")

            evidence_id = f"EVID-{uuid.uuid4().hex[:12].upper()}"
            submitted_at = _normalize_utc(payload.submitted_at)
            with _VAULT_TX_LOCK:
                vault_entry = _vault_in_session(session).record_event(
                    tenant_id=clean_tenant_id,
                    workflow_id=clean_plan_id,
                    event_type="remediation.evidence_submitted",
                    subject_type="remediation_action",
                    subject_id=action_rec.action_id,
                    actor_id=payload.submitted_by,
                    artifact_ref=payload.artifact_ref,
                    artifact_sha256=payload.artifact_sha256,
                    payload={
                        "evidence_id": evidence_id,
                        "remediation_id": clean_plan_id,
                        "action_id": action_rec.action_id,
                        "evidence_type": payload.evidence_type,
                        "artifact_ref": payload.artifact_ref,
                        "artifact_sha256": payload.artifact_sha256,
                        "linked_vault_entry_id": clean_vault_id,
                        "submitted_at": submitted_at.isoformat(),
                    },
                )

            evidence_row = RemediationResolutionEvidenceRecord(
                evidence_id=evidence_id,
                remediation_id=clean_plan_id,
                action_id=action_rec.action_id,
                tenant_id=clean_tenant_id,
                evidence_type=payload.evidence_type,
                description=payload.description,
                artifact_ref=payload.artifact_ref,
                artifact_sha256=payload.artifact_sha256,
                submitted_by=payload.submitted_by,
                submitted_at=submitted_at,
                verification_verdict=EvidenceVerificationVerdict.PENDING.value,
                verification_issues=[],
                vault_entry_id=clean_vault_id or vault_entry["entry_id"],
            )
            result = _evidence_record_to_schema(evidence_row)
            session.add(evidence_row)
            session.commit()
            return result
        except Exception:
            session.rollback()
            raise


def get_resolution_evidence(
    plan_id: str,
    tenant_id: str,
    *,
    action_id: Optional[str] = None,
) -> list[RemediationResolutionEvidence]:
    """Retrieve resolution evidence strictly scoped by tenant_id and plan_id."""
    _require_action_db()
    clean_plan_id = _require_non_blank(plan_id, "plan_id")
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    clean_action_id = (
        _require_non_blank(action_id, "action_id") if action_id is not None else None
    )

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        plan_rec = session.scalar(
            select(RemediationPlanRecord).where(
                RemediationPlanRecord.remediation_id == clean_plan_id,
                RemediationPlanRecord.tenant_id == clean_tenant_id,
            )
        )
        if plan_rec is None:
            raise LookupError(f"Plan '{clean_plan_id}' not found.")

        stmt = select(RemediationResolutionEvidenceRecord).where(
            RemediationResolutionEvidenceRecord.remediation_id == clean_plan_id,
            RemediationResolutionEvidenceRecord.tenant_id == clean_tenant_id,
        )
        if clean_action_id is not None:
            stmt = stmt.where(RemediationResolutionEvidenceRecord.action_id == clean_action_id)
        stmt = stmt.order_by(
            asc(RemediationResolutionEvidenceRecord.submitted_at),
            asc(RemediationResolutionEvidenceRecord.evidence_id),
        )
        rows = session.scalars(stmt).all()
        return [_evidence_record_to_schema(row) for row in rows]


def _compute_accessible_artifact_sha256(
    artifact_ref: str,
    evidence_id: str,
) -> tuple[Optional[str], Optional[str]]:
    """Compute SHA-256 of an accessible local file artifact; return ARTIFACT_INACCESSIBLE otherwise."""
    raw = (artifact_ref or "").strip()
    if not raw:
        return None, f"ARTIFACT_INACCESSIBLE:{evidence_id}"

    parsed = urlparse(raw)
    if parsed.scheme == "file":
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            return None, f"ARTIFACT_INACCESSIBLE:{evidence_id}"
        local_path = Path(url2pathname(parsed.path))
    elif parsed.scheme and len(parsed.scheme) > 1:
        return None, f"ARTIFACT_INACCESSIBLE:{evidence_id}"
    else:
        local_path = Path(raw)

    try:
        if not local_path.is_file():
            return None, f"ARTIFACT_INACCESSIBLE:{evidence_id}"
        digest = hashlib.sha256()
        with local_path.open("rb") as fh:
            while chunk := fh.read(65536):
                digest.update(chunk)
        return digest.hexdigest().lower(), None
    except OSError:
        return None, f"ARTIFACT_INACCESSIBLE:{evidence_id}"


def verify_resolution_evidence(
    plan_id: str,
    evidence_id: str,
    tenant_id: str,
    *,
    period_start: Optional[datetime] = None,
    period_end: Optional[datetime] = None,
    require_signoff: bool = True,
    signoff: Optional[dict[str, Any] | str] = None,
    verifier_id: Optional[str] = None,
    verifier_role: Optional[str] = None,
) -> RemediationResolutionEvidence:
    """Deterministically verify resolution evidence, update action status if qualified, and log to Audit Vault."""
    _require_action_db()
    if check_evidence is None:
        raise RuntimeError("Deterministic verifier check_evidence is unavailable.")

    clean_plan_id = _require_non_blank(plan_id, "plan_id")
    clean_evidence_id = _require_non_blank(evidence_id, "evidence_id")
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    now = datetime.now(timezone.utc)

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        try:
            plan_rec = session.scalar(
                select(RemediationPlanRecord).where(
                    RemediationPlanRecord.remediation_id == clean_plan_id,
                    RemediationPlanRecord.tenant_id == clean_tenant_id,
                )
            )
            if plan_rec is None:
                raise LookupError(f"Plan '{clean_plan_id}' not found.")
            if plan_rec.review_status == ReviewStatus.CLOSED.value:
                raise ValueError(f"Plan '{clean_plan_id}' is already CLOSED.")
            if plan_rec.review_status not in (
                ReviewStatus.APPROVED.value,
                ReviewStatus.DISPATCHED.value,
            ):
                raise ValueError(
                    f"Plan '{clean_plan_id}' is in status '{plan_rec.review_status}' and cannot verify evidence."
                )

            evidence_row = session.scalar(
                select(RemediationResolutionEvidenceRecord).where(
                    RemediationResolutionEvidenceRecord.evidence_id == clean_evidence_id,
                    RemediationResolutionEvidenceRecord.tenant_id == clean_tenant_id,
                )
            )
            if evidence_row is None:
                raise LookupError(f"Evidence '{clean_evidence_id}' not found.")
            if evidence_row.remediation_id != clean_plan_id:
                raise ValueError(
                    f"Evidence '{clean_evidence_id}' does not belong to plan '{clean_plan_id}'."
                )

            action_row = session.scalar(
                select(RemediationActionRecord).where(
                    RemediationActionRecord.action_id == evidence_row.action_id,
                    RemediationActionRecord.tenant_id == clean_tenant_id,
                    RemediationActionRecord.remediation_id == clean_plan_id,
                )
            )
            if action_row is None:
                raise LookupError(f"Action '{evidence_row.action_id}' not found for plan '{clean_plan_id}'.")

            start_dt = _normalize_utc(period_start) if period_start is not None else _normalize_utc(plan_rec.created_at)
            end_dt = _normalize_utc(period_end) if period_end is not None else now
            if start_dt > end_dt:
                raise ValueError("period_start must not be after period_end.")

            actual_sha256, accessibility_issue = _compute_accessible_artifact_sha256(
                evidence_row.artifact_ref,
                evidence_row.evidence_id,
            )

            effective_signoff = signoff if signoff else None
            ctx = {
                "period": {
                    "start": start_dt.isoformat(timespec="microseconds"),
                    "end": end_dt.isoformat(timespec="microseconds"),
                },
                "artefacts": [
                    {
                        "id": evidence_row.evidence_id,
                        "sha256": actual_sha256 if actual_sha256 is not None else evidence_row.artifact_sha256,
                        "stored_sha256": evidence_row.artifact_sha256,
                        "timestamp": _normalize_utc(evidence_row.submitted_at).isoformat(timespec="microseconds"),
                    }
                ],
                "require_signoff": bool(require_signoff),
                "signoff": effective_signoff,
            }
            issues: list[str] = list(check_evidence(ctx))

            if evidence_row.vault_entry_id and AuditEvidenceEntry is not None:
                vault_row = session.scalar(
                    select(AuditEvidenceEntry).where(
                        AuditEvidenceEntry.entry_id == evidence_row.vault_entry_id,
                        AuditEvidenceEntry.tenant_id == clean_tenant_id,
                    )
                )
                if (
                    vault_row is not None
                    and vault_row.artifact_sha256
                    and vault_row.artifact_sha256.lower() != evidence_row.artifact_sha256.lower()
                ):
                    issues.append(f"VAULT_HASH_MISMATCH:{evidence_row.evidence_id}")

            if accessibility_issue is not None:
                issues.append(accessibility_issue)

            if not require_signoff and effective_signoff is None and plan_rec.human_review_required:
                issues.append(f"HUMAN_SIGNOFF_REQUIRED:{evidence_row.evidence_id}")

            hard_fail = any(
                issue.startswith(("HASH_MISMATCH:", "VAULT_HASH_MISMATCH:", "OUT_OF_PERIOD:"))
                or issue == "MISSING_SIGNOFF"
                for issue in issues
            )
            if not issues:
                verdict = EvidenceVerificationVerdict.VERIFIED
            elif hard_fail:
                verdict = EvidenceVerificationVerdict.FAILED
            else:
                verdict = EvidenceVerificationVerdict.NEEDS_HUMAN

            evidence_row.verification_verdict = verdict.value
            evidence_row.verification_issues = issues
            session.flush()

            action_evidences = session.scalars(
                select(RemediationResolutionEvidenceRecord).where(
                    RemediationResolutionEvidenceRecord.action_id == action_row.action_id,
                    RemediationResolutionEvidenceRecord.tenant_id == clean_tenant_id,
                )
            ).all()
            all_action_evidence_verified = bool(action_evidences) and all(
                row.verification_verdict == EvidenceVerificationVerdict.VERIFIED.value
                for row in action_evidences
            )
            if all_action_evidence_verified and action_row.status == ActionStatus.RESOLVED.value:
                action_row.status = ActionStatus.VERIFIED.value
                action_row.updated_at = now
            elif not all_action_evidence_verified and action_row.status == ActionStatus.VERIFIED.value:
                action_row.status = ActionStatus.RESOLVED.value
                action_row.updated_at = now

            actor_id = verifier_id
            actor_role = verifier_role
            if isinstance(effective_signoff, dict):
                actor_id = actor_id or effective_signoff.get("reviewer_id") or effective_signoff.get("signed_off_by")
                actor_role = actor_role or effective_signoff.get("reviewer_role") or effective_signoff.get("role")
            elif isinstance(effective_signoff, str) and not actor_id:
                actor_id = effective_signoff.strip() or None

            with _VAULT_TX_LOCK:
                _vault_in_session(session).record_event(
                    tenant_id=clean_tenant_id,
                    workflow_id=clean_plan_id,
                    event_type="remediation.evidence_verified",
                    subject_type="resolution_evidence",
                    subject_id=evidence_row.evidence_id,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    artifact_ref=evidence_row.artifact_ref,
                    artifact_sha256=actual_sha256 or evidence_row.artifact_sha256,
                    payload={
                        "evidence_id": evidence_row.evidence_id,
                        "action_id": action_row.action_id,
                        "verdict": verdict.value,
                        "issues": issues,
                        "stored_sha256": evidence_row.artifact_sha256,
                        "measured_sha256": actual_sha256,
                        "action_status": action_row.status,
                    },
                )

            result = _evidence_record_to_schema(evidence_row)
            session.commit()
            return result
        except Exception:
            session.rollback()
            raise


def close_remediation_plan(
    plan_id: str,
    tenant_id: str,
    *,
    closed_by: Optional[str] = None,
    actor_role: Optional[str] = None,
    notes: Optional[str] = None,
) -> RemediationClosureResult:
    """Verify all actions and evidence qualify, create final Audit Evidence Pack, and mark plan CLOSED atomically."""
    _require_action_db()
    clean_plan_id = _require_non_blank(plan_id, "plan_id")
    clean_tenant_id = _require_non_blank(tenant_id, "tenant_id")
    clean_closed_by = closed_by.strip() or None if isinstance(closed_by, str) else None
    clean_actor_role = actor_role.strip() or None if isinstance(actor_role, str) else None
    clean_notes = notes.strip() or None if isinstance(notes, str) else None
    closed_at = datetime.now(timezone.utc)

    with SessionLocal() as session:
        if set_tenant_context is not None:
            set_tenant_context(session, clean_tenant_id)
        try:
            plan_rec = session.scalar(
                select(RemediationPlanRecord).where(
                    RemediationPlanRecord.remediation_id == clean_plan_id,
                    RemediationPlanRecord.tenant_id == clean_tenant_id,
                )
            )
            if plan_rec is None:
                raise LookupError(f"Plan '{clean_plan_id}' not found.")
            if plan_rec.review_status == ReviewStatus.CLOSED.value:
                raise ValueError(f"Plan '{clean_plan_id}' is already CLOSED.")
            if plan_rec.review_status != ReviewStatus.DISPATCHED.value:
                raise ValueError(
                    f"Plan '{clean_plan_id}' is in status '{plan_rec.review_status}' and must be DISPATCHED with verified actions before closure."
                )

            action_rows = session.scalars(
                select(RemediationActionRecord)
                .where(
                    RemediationActionRecord.remediation_id == clean_plan_id,
                    RemediationActionRecord.tenant_id == clean_tenant_id,
                )
                .order_by(asc(RemediationActionRecord.created_at), asc(RemediationActionRecord.action_id))
            ).all()
            if not action_rows:
                raise ValueError(f"Plan '{clean_plan_id}' has no remediation actions to close.")

            unqualified_actions = [
                f"{row.action_id}:{row.status}"
                for row in action_rows
                if row.status not in (ActionStatus.VERIFIED.value, ActionStatus.WAIVED.value)
            ]
            if unqualified_actions:
                raise ValueError(
                    "All actions must be VERIFIED or WAIVED before closure; remaining: "
                    + ", ".join(unqualified_actions)
                )

            evidence_rows = session.scalars(
                select(RemediationResolutionEvidenceRecord)
                .where(
                    RemediationResolutionEvidenceRecord.remediation_id == clean_plan_id,
                    RemediationResolutionEvidenceRecord.tenant_id == clean_tenant_id,
                )
                .order_by(
                    asc(RemediationResolutionEvidenceRecord.submitted_at),
                    asc(RemediationResolutionEvidenceRecord.evidence_id),
                )
            ).all()

            blocking_evidence = [
                f"{row.evidence_id}:{row.verification_verdict}"
                for row in evidence_rows
                if row.verification_verdict != EvidenceVerificationVerdict.VERIFIED.value
            ]
            if blocking_evidence:
                raise ValueError(
                    "All resolution evidence must be VERIFIED before closure; unverified: "
                    + ", ".join(blocking_evidence)
                )

            verified_action_ids = [
                row.action_id for row in action_rows if row.status == ActionStatus.VERIFIED.value
            ]
            waived_action_ids = [
                row.action_id for row in action_rows if row.status == ActionStatus.WAIVED.value
            ]
            evidenced_action_ids = {
                row.action_id
                for row in evidence_rows
                if row.verification_verdict == EvidenceVerificationVerdict.VERIFIED.value
            }
            missing_evidence_actions = [
                aid for aid in verified_action_ids if aid not in evidenced_action_ids
            ]
            if missing_evidence_actions:
                raise ValueError(
                    "VERIFIED actions require verified resolution evidence before closure: "
                    + ", ".join(missing_evidence_actions)
                )

            evidence_records_summary = [
                {
                    "evidence_id": row.evidence_id,
                    "action_id": row.action_id,
                    "evidence_type": row.evidence_type,
                    "artifact_ref": row.artifact_ref,
                    "artifact_sha256": row.artifact_sha256,
                    "submitted_by": row.submitted_by,
                    "submitted_at": _normalize_utc(row.submitted_at).isoformat(),
                    "verification_verdict": row.verification_verdict,
                    "vault_entry_id": row.vault_entry_id,
                }
                for row in evidence_rows
            ]
            artifact_refs = sorted({row.artifact_ref for row in evidence_rows if row.artifact_ref})
            evidence_ids = [row.evidence_id for row in evidence_rows]

            with _VAULT_TX_LOCK:
                vault = _vault_in_session(session)
                closure_event = vault.record_event(
                    tenant_id=clean_tenant_id,
                    workflow_id=clean_plan_id,
                    event_type="remediation.plan_closed",
                    subject_type="remediation_plan",
                    subject_id=clean_plan_id,
                    actor_id=clean_closed_by,
                    actor_role=clean_actor_role,
                    payload={
                        "remediation_id": clean_plan_id,
                        "verified_action_ids": verified_action_ids,
                        "waived_action_ids": waived_action_ids,
                        "evidence_ids": evidence_ids,
                        "artifact_refs": artifact_refs,
                        "notes": clean_notes,
                        "closed_at": closed_at.isoformat(),
                    },
                )

                canonical_payload = {
                    "tenant_id": clean_tenant_id,
                    "workflow_id": clean_plan_id,
                    "remediation_id": clean_plan_id,
                    "plan_audit_hash": plan_rec.audit_hash,
                    "verified_action_ids": verified_action_ids,
                    "waived_action_ids": waived_action_ids,
                    "evidence_records": evidence_records_summary,
                    "artifact_refs": artifact_refs,
                    "closure_event_id": closure_event["entry_id"],
                    "closed_at": closed_at.isoformat(),
                }
                manifest = {
                    "tenant_id": clean_tenant_id,
                    "workflow_id": clean_plan_id,
                    "artifact_refs": artifact_refs,
                    "agent_version": "orchestration.audit/1.0",
                    "closure_verified": True,
                    "implementation_status": "VERIFIED_CLOSED",
                    "closure_event_id": closure_event["entry_id"],
                }
                pack = vault.create_evidence_pack(
                    tenant_id=clean_tenant_id,
                    workflow_id=clean_plan_id,
                    manifest=manifest,
                    canonical_payload=canonical_payload,
                    export_metadata={
                        "closure_verified": True,
                        "implementation_status": "VERIFIED_CLOSED",
                        "closure_event_id": closure_event["entry_id"],
                        "closed_by": clean_closed_by,
                        "actor_role": clean_actor_role,
                        "notes": clean_notes,
                    },
                )

            plan = RemediationPlan.model_validate(plan_rec.plan_json)
            plan.review_status = ReviewStatus.CLOSED
            plan.closure_verified = True
            plan.closed_at = closed_at
            plan.closure_pack_id = pack["pack_id"]
            plan.closure_evidence_pack_ref = pack["evidence_pack_ref"]

            plan_rec.review_status = ReviewStatus.CLOSED.value
            plan_rec.plan_json = plan.model_dump(mode="json")
            plan_rec.updated_at = closed_at

            closure_result = RemediationClosureResult(
                remediation_id=clean_plan_id,
                tenant_id=clean_tenant_id,
                review_status=ReviewStatus.CLOSED,
                closure_verified=True,
                implementation_status="VERIFIED_CLOSED",
                verified_action_ids=verified_action_ids,
                waived_action_ids=waived_action_ids,
                evidence_ids=evidence_ids,
                artifact_refs=artifact_refs,
                closure_event_id=closure_event["entry_id"],
                pack_id=pack["pack_id"],
                evidence_pack_ref=pack["evidence_pack_ref"],
                manifest_hash=pack["manifest_hash"],
                closed_at=closed_at,
            )
            session.commit()
            return closure_result
        except Exception:
            session.rollback()
            raise
