"""PostgreSQL persistence layer for Remediation Plans and Human Review decisions."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from app.db import SessionLocal
from app.models import RemediationDecisionRecord, RemediationPlanRecord

try:
    from .schemas import RemediationPlan, ReviewDecision
except ImportError:
    from schemas import RemediationPlan, ReviewDecision


def save_plan(plan: RemediationPlan, tenant_id: str = "default") -> RemediationPlan:
    """Insert or update a RemediationPlan in PostgreSQL."""
    plan_dict = plan.model_dump(mode="json")
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        existing = session.get(RemediationPlanRecord, plan.remediation_id)
        if existing is not None and existing.tenant_id != tenant_id:
            raise PermissionError("Remediation plan belongs to another tenant")
        if existing is None:
            rec = RemediationPlanRecord(
                remediation_id=plan.remediation_id,
                impact_id=plan.impact_id,
                tenant_id=tenant_id,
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


def get_plan(plan_id: str, tenant_id: str = "default") -> Optional[RemediationPlan]:
    """Load a RemediationPlan only within the authenticated tenant boundary."""
    with SessionLocal() as session:
        rec = session.scalar(select(RemediationPlanRecord).where(
            RemediationPlanRecord.remediation_id == plan_id,
            RemediationPlanRecord.tenant_id == tenant_id,
        ))
        if rec is None:
            return None
        return RemediationPlan.model_validate(rec.plan_json)


def record_decision_in_db(
    plan: RemediationPlan,
    decision: ReviewDecision,
    tenant_id: str = "default",
) -> RemediationPlan:
    """Persist a ReviewDecisionRecord and update the parent RemediationPlanRecord."""
    now = datetime.now(timezone.utc)
    plan_dict = plan.model_dump(mode="json")
    with SessionLocal() as session:
        rec = session.get(RemediationPlanRecord, plan.remediation_id)
        if rec is not None and rec.tenant_id != tenant_id:
            raise PermissionError("Remediation plan belongs to another tenant")
        if rec is None:
            rec = RemediationPlanRecord(
                remediation_id=plan.remediation_id,
                impact_id=plan.impact_id,
                tenant_id=tenant_id,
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

        if session.get(RemediationDecisionRecord, decision.decision_id) is None:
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
        session.commit()
    return plan
