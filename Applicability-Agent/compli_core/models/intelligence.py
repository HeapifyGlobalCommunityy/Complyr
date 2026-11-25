"""
Regulatory Intelligence Data Model
Represents ingested regulatory updates, circulars, and change detection events.
Powers the Regulatory Intelligence module in Complyr.
"""

from typing import List, Optional
from enum import Enum
from pydantic import BaseModel, Field


class RegulatoryChangeType(str, Enum):
    NEW_REGULATION = "NEW_REGULATION"
    AMENDMENT = "AMENDMENT"
    CLARIFICATION = "CLARIFICATION"
    DRAFT_CONSULTATION = "DRAFT_CONSULTATION"


class RegulatoryUpdate(BaseModel):
    """
    An ingested regulatory update or circular detected from RBI releases.
    """
    update_id: str = Field(..., description="Unique update identifier, e.g. 'REG-UPD-2024-01'")
    regulation_id: str = Field(..., description="Linked regulation ID in core repository")
    circular_number: str = Field(..., description="Official RBI reference string")
    title: str = Field(..., description="Official title of circular")
    department: str = Field("Department of Regulation", description="RBI department")
    issue_date: str = Field(..., description="Date circular published (YYYY-MM-DD)")
    effective_date: str = Field(..., description="Date requirements become enforceable (YYYY-MM-DD)")
    
    change_type: RegulatoryChangeType = Field(RegulatoryChangeType.NEW_REGULATION, description="Nature of the change")
    summary: str = Field(..., description="Executive summary of the regulatory change")
    
    impacted_categories: List[str] = Field(
        default_factory=list, 
        description="Target segments, e.g. ['Digital Lending', 'Base Layer NBFCs', 'Deposit Taking']"
    )
    changed_clauses_count: int = Field(0, description="Total clauses created or amended")
    source_url: Optional[str] = Field(None, description="Official RBI circular web URL")
    
    is_sample_data: bool = Field(True, description="Demonstration vs verified data flag")
    integration_source: str = Field(
        "Team 1 Ingestion Pipeline (Simulated Integration Point)",
        description="Originating ingestion system"
    )
