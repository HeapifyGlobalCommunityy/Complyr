"""
Impact Assessment Models (Agent 4 Contract)
Structured output definitions for Agent 4's business impact determinations.
"""

from typing import List, Optional, Dict, Any
from enum import Enum
from pydantic import BaseModel, Field


class ImpactSeverity(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NONE = "NONE"


class BusinessArea(str, Enum):
    PRODUCTS = "PRODUCTS"
    POLICIES = "POLICIES"
    INTERNAL_CONTROLS = "INTERNAL_CONTROLS"
    SOFTWARE_SYSTEMS = "SOFTWARE_SYSTEMS"
    VENDORS_AND_LSPS = "VENDORS_AND_LSPS"
    CUSTOMER_JOURNEYS = "CUSTOMER_JOURNEYS"
    REPORTING_PROCESSES = "REPORTING_PROCESSES"


AREA_DISPLAY_NAMES = {
    BusinessArea.PRODUCTS: "Loan Products & Offerings",
    BusinessArea.POLICIES: "Governance & Credit Policies",
    BusinessArea.INTERNAL_CONTROLS: "Internal Controls & Audit",
    BusinessArea.SOFTWARE_SYSTEMS: "Core Tech, LMS & Digital Systems",
    BusinessArea.VENDORS_AND_LSPS: "Vendors & Lending Service Providers (LSPs)",
    BusinessArea.CUSTOMER_JOURNEYS: "Borrower Journey & Disclosures",
    BusinessArea.REPORTING_PROCESSES: "Regulatory Returns & RBI Reporting",
}


class BusinessImpact(BaseModel):
    """
    An individual concrete operational impact on a specific business area of the NBFC.
    """
    impact_id: str = Field(..., description="Unique ID for this impact entry, e.g. 'IMP-001'")
    business_area: BusinessArea = Field(..., description="Affected operational dimension")
    area_display_name: str = Field(..., description="Friendly label for UI display")
    impact_title: str = Field(..., description="Concise headline of the impact")
    explanation: str = Field(
        ..., 
        description="Detailed explanation of WHY this specific business area is affected based on NBFC profile"
    )
    severity: ImpactSeverity = Field(..., description="Impact severity: HIGH, MEDIUM, or LOW")
    severity_rationale: str = Field(..., description="Justification for why this severity was assigned")
    recommended_actions: List[str] = Field(
        default_factory=list,
        description="Practical next steps for the compliance, tech, or operations team"
    )
    
    # Traceability back to source clause
    supporting_clause_id: str = Field(..., description="ID of the triggering regulatory clause")
    supporting_clause_number: str = Field(..., description="Clause number, e.g. 'Clause 3.1'")
    supporting_clause_heading: str = Field(..., description="Clause heading")
    supporting_clause_text: str = Field(..., description="Exact regulatory text extract")
    
    # Safety flag
    human_review_required: bool = Field(
        False, 
        description="Flag set if impact severity or scope cannot be verified automatically"
    )
    human_review_notes: Optional[str] = Field(
        None, 
        description="Reason why human verification is recommended for this item"
    )


class ImpactAssessment(BaseModel):
    """
    The structured output contract produced by Agent 4 (Impact Agent).
    """
    assessment_id: str = Field(..., description="Unique ID for this impact assessment")
    applicability_assessment_id: str = Field(..., description="Reference to Agent 3's assessment ID")
    nbfc_id: str = Field(..., description="ID of the evaluated NBFC")
    nbfc_name: str = Field(..., description="Legal name of the evaluated NBFC")
    regulation_id: str = Field(..., description="ID of the evaluated regulation")
    regulation_title: str = Field(..., description="Title of the evaluated regulation")
    circular_number: str = Field(..., description="Official circular reference")
    is_sample_data: bool = Field(False, description="Flag indicating if sample/demo data was evaluated")
    
    applicability_status: str = Field(
        ..., 
        description="Status received from Agent 3 (APPLICABLE, NOT_APPLICABLE, NEEDS_HUMAN_REVIEW)"
    )
    
    overall_severity: ImpactSeverity = Field(
        ImpactSeverity.NONE,
        description="Peak severity across all identified business impacts"
    )
    
    total_impacts_count: int = Field(0, description="Total number of discrete business impacts identified")
    impacts_by_area: Dict[str, int] = Field(
        default_factory=dict,
        description="Count of impacts grouped by business area"
    )
    
    impacts: List[BusinessImpact] = Field(
        default_factory=list,
        description="List of all concrete business impacts mapped"
    )
    
    executive_summary: str = Field(
        ..., 
        description="High-level narrative summary of operational impacts for leadership"
    )
    
    human_review_required: bool = Field(
        False, 
        description="True if any impact requires compliance officer sign-off"
    )
    human_review_items: List[str] = Field(
        default_factory=list,
        description="Summary of flags needing human review"
    )
    
    assessed_at: str = Field(..., description="ISO 8601 timestamp")
