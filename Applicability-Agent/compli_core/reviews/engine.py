"""
Review & Approvals Engine
Manages the human review queue, stores reviewer comments, and handles sign-offs.
Powers the Review & Approvals module in Complyr.
"""

import os
import json
import uuid
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any

from compli_core.models.applicability import ApplicabilityResult, ApplicabilityStatus
from compli_core.models.impact import ImpactAssessment
from compli_core.models.review import HumanReviewItem, ReviewStatus


class ReviewEngine:
    """
    Manages the compliance officer human review queue and sign-off workflows.
    """

    def __init__(self, data_file_path: Optional[str] = None):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.data_dir = os.path.join(base_dir, "data")
        self.data_file_path = data_file_path or os.path.join(self.data_dir, "human_reviews.json")
        self._ensure_data_file()

    def check_and_enqueue_review(
        self,
        applicability: ApplicabilityResult,
        impact: ImpactAssessment
    ) -> Optional[HumanReviewItem]:
        """
        If the assessment triggered human review, enqueues it for compliance officer sign-off.
        """
        needs_review = (
            applicability.human_review_required or
            impact.human_review_required or
            applicability.status == ApplicabilityStatus.NEEDS_HUMAN_REVIEW
        )

        if not needs_review:
            return None

        triggers = list(applicability.human_review_triggers) + list(impact.human_review_items)
        if not triggers:
            triggers = ["Uncertain classification criteria requires compliance officer validation."]

        trigger_text = "; ".join(triggers)
        uncertainty_type = "MISSING_DATA" if applicability.missing_information_flags else "DRAFT_FRAMEWORK"

        now = datetime.now(timezone.utc).isoformat()
        review_item = HumanReviewItem(
            review_id=f"REV-{uuid.uuid4().hex[:6].upper()}",
            assessment_id=applicability.assessment_id,
            regulation_id=applicability.regulation_id,
            circular_number=applicability.circular_number,
            regulation_title=applicability.regulation_title,
            nbfc_id=applicability.nbfc_id,
            nbfc_name=applicability.nbfc_name,
            trigger_reason=trigger_text,
            uncertainty_type=uncertainty_type,
            status=ReviewStatus.PENDING,
            flagged_clauses=applicability.applicable_clause_ids,
            created_at=now
        )

        self._save_review_item(review_item)
        return review_item

    def get_all_reviews(self) -> List[HumanReviewItem]:
        """Returns all review queue items."""
        if not os.path.exists(self.data_file_path):
            return []
        try:
            with open(self.data_file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return [HumanReviewItem(**item) for item in data]
        except Exception:
            return []

    def get_pending_reviews(self) -> List[HumanReviewItem]:
        """Returns review items with PENDING status."""
        return [r for r in self.get_all_reviews() if r.status == ReviewStatus.PENDING]

    def update_review_decision(
        self,
        review_id: str,
        decision: str,
        reviewer_name: str,
        comments: str,
        reviewer_role: str = "Chief Compliance Officer (CCO)"
    ) -> bool:
        """Records human sign-off decision (APPROVED, REJECTED, CHANGES_REQUESTED)."""
        reviews = self.get_all_reviews()
        found = False
        now = datetime.now(timezone.utc).isoformat()

        for r in reviews:
            if r.review_id == review_id:
                r.status = ReviewStatus(decision)
                r.reviewer_name = reviewer_name
                r.reviewer_role = reviewer_role
                r.reviewer_comments = comments
                r.reviewed_at = now
                found = True
                break

        if found:
            with open(self.data_file_path, "w", encoding="utf-8") as f:
                json.dump([r.model_dump() for r in reviews], f, indent=2)
        return found

    def _ensure_data_file(self):
        if not os.path.exists(self.data_file_path):
            os.makedirs(os.path.dirname(self.data_file_path), exist_ok=True)
            with open(self.data_file_path, "w", encoding="utf-8") as f:
                json.dump([], f)

    def _save_review_item(self, item: HumanReviewItem):
        existing = self.get_all_reviews()
        # Prepend new item
        existing.insert(0, item)
        with open(self.data_file_path, "w", encoding="utf-8") as f:
            json.dump([r.model_dump() for r in existing], f, indent=2)
