"""
Remediation Action Data Model
Represents concrete operational compliance tasks assigned to organizational departments.
Powers the Remediation Centre in Complyr.
"""

from typing import List, Optional
from enum import Enum
from pydantic import BaseModel, Field


class RemediationPriority(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class RemediationStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    UNDER_REVIEW = "UNDER_REVIEW"


class RemediationDepartment(str, Enum):
    TECHNOLOGY = "Technology & Core LMS"
    COMPLIANCE = "Legal & Compliance"
    INTERNAL_AUDIT = "Internal Audit & Risk"
    PRODUCT = "Product & Credit Policy"
    VENDORS = "Vendor & LSP Management"
    OPERATIONS = "Operations & Customer Care"
    FINANCE = "Finance & Regulatory Reporting"


class RemediationTask(BaseModel):
    """
    An individual remediation action item assigned to a department with a deadline.
    """
    task_id: str = Field(..., description="Unique remediation task ID, e.g. 'REM-001'")
    assessment_id: str = Field(..., description="Source assessment reference")
    regulation_id: str = Field(..., description="Source regulation ID")
    circular_number: str = Field(..., description="RBI circular reference")
    nbfc_id: str = Field(..., description="Associated NBFC ID")
    
    title: str = Field(..., description="Actionable title")
    description: str = Field(..., description="Detailed operational instructions")
    business_area: str = Field(..., description="Affected operational dimension")
    
    department: RemediationDepartment = Field(..., description="Responsible business department")
    priority: RemediationPriority = Field(..., description="Action priority based on impact severity")
    status: RemediationStatus = Field(RemediationStatus.OPEN, description="Current workflow state")
    
    due_date: str = Field(..., description="Target completion deadline (YYYY-MM-DD)")
    days_remaining: int = Field(..., description="Calculated days remaining until deadline")
    
    source_clause_id: str = Field(..., description="Direct citation to source clause ID")
    source_clause_number: str = Field(..., description="Clause number, e.g. 'Clause 3.1'")
    source_clause_heading: str = Field(..., description="Clause title")
    source_clause_text: str = Field(..., description="Exact regulatory requirement extract")
    
    assigned_to: Optional[str] = Field("Unassigned (Department Queue)", description="Individual assignee name or title")
    action_steps: List[str] = Field(default_factory=list, description="Step-by-step checklist")
    notes: Optional[str] = Field(None, description="Department progress notes")
    updated_at: str = Field(..., description="ISO timestamp of last status update")
