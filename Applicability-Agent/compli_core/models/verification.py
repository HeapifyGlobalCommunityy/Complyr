"""
Compliance Verification Data Model
Represents the automated evidence verification stage of the Complyr workflow.
Checks whether sufficient evidence exists, tests source citations, and flags evidentiary gaps.
"""

from typing import List, Optional, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field


class VerificationStatus(str, Enum):
    VERIFIED = "VERIFIED"
    PARTIALLY_VERIFIED = "PARTIALLY_VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    ACTION_REQUIRED = "ACTION_REQUIRED"


class VerificationCheck(BaseModel):
    """
    An individual evidence verification check result.
    """
    check_id: str = Field(..., description="Unique check ID, e.g. 'CHK-001'")
    check_name: str = Field(..., description="Descriptive title of verification check")
    category: str = Field(..., description="'SOURCE_CITATION', 'ATTRIBUTE_SUFFICIENCY', 'CLAUSE_GROUNDING', 'CONSISTENCY'")
    passed: bool = Field(..., description="Whether the check passed")
    details: str = Field(..., description="Outcome description or gap explanation")
    evidence_ref: Optional[str] = Field(None, description="Clause ID or attribute referenced")
    severity_if_failed: str = Field("MEDIUM", description="'HIGH', 'MEDIUM', 'LOW'")


class ComplianceVerificationResult(BaseModel):
    """
    Structured result of the Compliance Verification stage.
    """
    verification_id: str = Field(..., description="Unique verification execution ID")
    assessment_id: str = Field(..., description="Associated assessment ID")
    nbfc_id: str = Field(..., description="Target NBFC entity ID")
    regulation_id: str = Field(..., description="Evaluated regulation ID")
    
    status: VerificationStatus = Field(..., description="Overall verification outcome")
    verification_score: float = Field(..., ge=0.0, le=1.0, description="Evidentiary sufficiency score (0.0 - 1.0)")
    
    total_checks: int = Field(0, description="Total checks performed")
    passed_checks: int = Field(0, description="Number of checks passed")
    failed_checks: int = Field(0, description="Number of checks failed")
    
    checks: List[VerificationCheck] = Field(default_factory=list, description="Detailed check breakdown")
    missing_evidence_items: List[str] = Field(default_factory=list, description="List of missing evidence items")
    items_requiring_review: List[str] = Field(default_factory=list, description="Evidentiary gaps requiring sign-off")
    
    verified_at: str = Field(..., description="ISO 8601 timestamp")
