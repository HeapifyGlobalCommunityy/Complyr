"""
Applicability Result Models (Agent 3 Contract)
Structured output definitions for Agent 3's applicability determinations.
"""

from typing import List, Optional, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field


class ApplicabilityStatus(str, Enum):
    APPLICABLE = "APPLICABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"


class ConfidenceLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ClauseEvidence(BaseModel):
    """
    Direct citation and supporting evidence for why a clause applies or was assessed.
    """
    clause_id: str = Field(..., description="ID of the cited clause")
    clause_number: str = Field(..., description="Human-readable clause reference, e.g. 'Clause 3.1'")
    heading: str = Field(..., description="Clause heading")
    text_snippet: str = Field(..., description="Exact regulatory text extract")
    why_matched: str = Field(..., description="Direct link explaining which NBFC attribute matched this clause")
    matched_criteria_summary: Dict[str, Any] = Field(
        default_factory=dict,
        description="Attribute comparisons (e.g. {'digital_lending_enabled': True})"
    )


class ApplicabilityResult(BaseModel):
    """
    The structured output contract produced by Agent 3 (Applicability Agent).
    """
    assessment_id: str = Field(..., description="Unique ID for this applicability evaluation")
    nbfc_id: str = Field(..., description="ID of the evaluated NBFC")
    nbfc_name: str = Field(..., description="Legal name of the evaluated NBFC")
    regulation_id: str = Field(..., description="ID of the evaluated regulation")
    regulation_title: str = Field(..., description="Title of the evaluated regulation")
    circular_number: str = Field(..., description="Circular reference number")
    is_sample_data: bool = Field(False, description="Flag indicating if sample/demo data was evaluated")
    
    # Core decision
    status: ApplicabilityStatus = Field(
        ..., 
        description="Final determination: APPLICABLE, NOT_APPLICABLE, or NEEDS_HUMAN_REVIEW"
    )
    confidence_score: float = Field(
        ..., 
        ge=0.0, 
        le=1.0, 
        description="Quantified decision confidence (0.0 to 1.0)"
    )
    confidence_level: ConfidenceLevel = Field(
        ..., 
        description="High/Medium/Low confidence classification"
    )
    
    # Explanations for compliance officers
    primary_reason: str = Field(
        ..., 
        description="Single concise sentence explaining the decision to a compliance officer"
    )
    detailed_reasons: List[str] = Field(
        default_factory=list,
        description="Bullet points with granular criteria comparisons"
    )
    
    # Evidence & traceability
    applicable_clause_ids: List[str] = Field(
        default_factory=list,
        description="List of IDs for all clauses that apply"
    )
    supporting_clauses: List[ClauseEvidence] = Field(
        default_factory=list,
        description="Detailed citations of source clauses supporting the determination"
    )
    
    # Safety and Human Review
    missing_information_flags: List[str] = Field(
        default_factory=list,
        description="List of NBFC profile fields missing that caused uncertainty"
    )
    human_review_required: bool = Field(
        False, 
        description="True if compliance officer review is mandatory before proceeding"
    )
    human_review_triggers: List[str] = Field(
        default_factory=list,
        description="Specific triggers requiring human review"
    )
    
    assessed_at: str = Field(..., description="ISO 8601 timestamp of evaluation")
