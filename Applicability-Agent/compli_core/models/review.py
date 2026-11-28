"""
Review & Approval Data Model
Manages human review queue, approval workflows, and reviewer sign-offs in Complyr.
"""

from typing import Optional, List
from enum import Enum
from pydantic import BaseModel, Field


class ReviewStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"


class HumanReviewItem(BaseModel):
    """
    An individual compliance item requiring human review or sign-off.
    """
    review_id: str = Field(..., description="Unique review record ID, e.g. 'REV-001'")
    assessment_id: str = Field(..., description="Associated assessment ID")
    regulation_id: str = Field(..., description="Associated regulation ID")
    circular_number: str = Field(..., description="Circular reference number")
    regulation_title: str = Field(..., description="Title of the regulation")
    nbfc_id: str = Field(..., description="Target NBFC entity ID")
    nbfc_name: str = Field(..., description="Target NBFC legal name")
    
    trigger_reason: str = Field(..., description="Specific trigger necessitating human intervention")
    uncertainty_type: str = Field("MISSING_DATA", description="'MISSING_DATA', 'DRAFT_FRAMEWORK', 'HIGH_SEVERITY_DISCRETION', 'POLICY_AMBIGUITY'")
    
    status: ReviewStatus = Field(ReviewStatus.PENDING, description="Current approval status")
    
    reviewer_name: Optional[str] = Field(None, description="Name of the compliance officer or auditor")
    reviewer_role: Optional[str] = Field("Chief Compliance Officer (CCO)", description="Role of the reviewer")
    reviewer_comments: Optional[str] = Field(None, description="Formal comments or notes entered by reviewer")
    
    flagged_clauses: List[str] = Field(default_factory=list, description="List of specific clause IDs under review")
    created_at: str = Field(..., description="ISO timestamp when flagged")
    reviewed_at: Optional[str] = Field(None, description="ISO timestamp when reviewed")
