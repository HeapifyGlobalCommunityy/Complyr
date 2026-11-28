"""
Remediation Engine
Generates, tracks, and manages operational remediation action tasks.
Powers the Remediation Centre in Complyr.
"""

import os
import json
import uuid
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Dict, Any

from compli_core.models.impact import ImpactAssessment, BusinessImpact, BusinessArea, ImpactSeverity
from compli_core.models.remediation import (
    RemediationTask,
    RemediationPriority,
    RemediationStatus,
    RemediationDepartment
)


class RemediationEngine:
    """
    Translates business impacts into assigned department tasks with deadlines and tracking.
    """

    def __init__(self, data_file_path: Optional[str] = None):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.data_dir = os.path.join(base_dir, "data")
        self.data_file_path = data_file_path or os.path.join(self.data_dir, "remediation_tasks.json")
        self._ensure_data_file()

    def generate_tasks_for_impact(
        self,
        impact_assessment: ImpactAssessment
    ) -> List[RemediationTask]:
        """
        Derives operational remediation tasks from an ImpactAssessment.
        """
        now = datetime.now(timezone.utc)
        tasks: List[RemediationTask] = []

        area_department_map = {
            BusinessArea.SOFTWARE_SYSTEMS.value: RemediationDepartment.TECHNOLOGY,
            BusinessArea.POLICIES.value: RemediationDepartment.COMPLIANCE,
            BusinessArea.INTERNAL_CONTROLS.value: RemediationDepartment.INTERNAL_AUDIT,
            BusinessArea.VENDORS_AND_LSPS.value: RemediationDepartment.VENDORS,
            BusinessArea.CUSTOMER_JOURNEYS.value: RemediationDepartment.OPERATIONS,
            BusinessArea.REPORTING_PROCESSES.value: RemediationDepartment.FINANCE,
            BusinessArea.PRODUCTS.value: RemediationDepartment.PRODUCT,
        }

        for imp in impact_assessment.impacts:
            dept = area_department_map.get(imp.business_area.value, RemediationDepartment.COMPLIANCE)

            # Assign priority & deadline based on severity
            if imp.severity == ImpactSeverity.HIGH:
                priority = RemediationPriority.CRITICAL
                days_offset = 15  # 15 days statutory remediation window for HIGH
            elif imp.severity == ImpactSeverity.MEDIUM:
                priority = RemediationPriority.HIGH
                days_offset = 30
            else:
                priority = RemediationPriority.MEDIUM
                days_offset = 60

            due_date = (now + timedelta(days=days_offset)).strftime("%Y-%m-%d")

            task = RemediationTask(
                task_id=f"REM-{uuid.uuid4().hex[:6].upper()}",
                assessment_id=impact_assessment.assessment_id,
                regulation_id=impact_assessment.regulation_id,
                circular_number=impact_assessment.circular_number,
                nbfc_id=impact_assessment.nbfc_id,
                title=f"{imp.impact_title} ({dept.value})",
                description=imp.explanation,
                business_area=imp.area_display_name,
                department=dept,
                priority=priority,
                status=RemediationStatus.OPEN,
                due_date=due_date,
                days_remaining=days_offset,
                source_clause_id=imp.supporting_clause_id,
                source_clause_number=imp.supporting_clause_number,
                source_clause_heading=imp.supporting_clause_heading,
                source_clause_text=imp.supporting_clause_text,
                assigned_to=f"Lead — {dept.value}",
                action_steps=imp.recommended_actions,
                notes=None,
                updated_at=now.isoformat()
            )
            tasks.append(task)

        # Save to persistent storage
        if tasks:
            self._save_tasks(tasks)

        return tasks

    def get_all_tasks(self) -> List[RemediationTask]:
        """Returns all persistent remediation tasks."""
        if not os.path.exists(self.data_file_path):
            return []
        try:
            with open(self.data_file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return [RemediationTask(**item) for item in data]
        except Exception:
            return []

    def update_task_status(
        self,
        task_id: str,
        new_status: str,
        notes: Optional[str] = None
    ) -> bool:
        """Updates the status of a specific remediation task."""
        tasks = self.get_all_tasks()
        found = False
        now = datetime.now(timezone.utc).isoformat()
        
        for t in tasks:
            if t.task_id == task_id:
                t.status = RemediationStatus(new_status)
                if notes:
                    t.notes = notes
                t.updated_at = now
                found = True
                break
        
        if found:
            with open(self.data_file_path, "w", encoding="utf-8") as f:
                json.dump([t.model_dump() for t in tasks], f, indent=2)
        return found

    def _ensure_data_file(self):
        if not os.path.exists(self.data_file_path):
            os.makedirs(os.path.dirname(self.data_file_path), exist_ok=True)
            with open(self.data_file_path, "w", encoding="utf-8") as f:
                json.dump([], f)

    def _save_tasks(self, new_tasks: List[RemediationTask]):
        existing = self.get_all_tasks()
        # Prepend new tasks, avoid duplicate task_ids
        existing_ids = {t.task_id for t in existing}
        filtered_new = [t for t in new_tasks if t.task_id not in existing_ids]
        combined = filtered_new + existing
        with open(self.data_file_path, "w", encoding="utf-8") as f:
            json.dump([t.model_dump() for t in combined], f, indent=2)
