"""
Regulatory Intelligence Engine
Handles regulatory updates ingestion, change detection, and circular categorization.
Powers the Regulatory Intelligence module in Complyr.
"""

import os
import json
from typing import List, Optional

from compli_core.models.regulation import RegulatoryDocument
from compli_core.models.intelligence import RegulatoryUpdate, RegulatoryChangeType


class RegulatoryIntelligenceEngine:
    """
    Manages incoming regulatory feeds and change detection.
    """

    def __init__(self, data_dir: Optional[str] = None):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.data_dir = data_dir or os.path.join(base_dir, "data")

    def get_regulatory_feed(self) -> List[RegulatoryUpdate]:
        """
        Loads and transforms cataloged regulations into an intelligence feed.
        """
        path = os.path.join(self.data_dir, "sample_regulations.json")
        if not os.path.exists(path):
            return []

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        updates: List[RegulatoryUpdate] = []
        for i, item in enumerate(data):
            title = item.get("title", "")
            is_draft = "draft" in title.lower() or "consultation" in title.lower()
            change_type = (
                RegulatoryChangeType.DRAFT_CONSULTATION if is_draft
                else RegulatoryChangeType.NEW_REGULATION
            )

            # Determine impacted categories
            scope = item.get("document_scope_criteria", {})
            cats = []
            if scope.get("requires_digital_lending"):
                cats.append("Digital Lending Entities")
            if scope.get("target_layers"):
                cats.extend(scope["target_layers"])
            if scope.get("deposit_status") == "DEPOSIT_TAKING_ONLY":
                cats.append("Deposit-Taking NBFCs (NBFC-D)")
            if scope.get("relevant_products"):
                cats.extend([p.replace("_", " ").title() for p in scope["relevant_products"]])

            update = RegulatoryUpdate(
                update_id=f"REG-UPD-{item.get('id', f'00{i}')}",
                regulation_id=item.get("id", ""),
                circular_number=item.get("circular_number", ""),
                title=title,
                department=item.get("department", "Department of Regulation"),
                issue_date=item.get("issue_date", ""),
                effective_date=item.get("effective_date", ""),
                change_type=change_type,
                summary=item.get("summary", ""),
                impacted_categories=cats or ["All NBFCs"],
                changed_clauses_count=len(item.get("clauses", [])),
                source_url=item.get("source_url"),
                is_sample_data=item.get("is_sample_data", True),
                integration_source="Team 1 Ingestion Pipeline (Simulated Feed)"
            )
            updates.append(update)

        return updates
