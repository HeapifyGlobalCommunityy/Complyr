"""
Regulatory Document and Clause Models
Structured representations of RBI circulars, Master Directions, and clauses.
"""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field


class ApplicabilityCriteria(BaseModel):
    """
    Structured scope rules defining who the clause or circular applies to.
    """
    target_layers: Optional[List[str]] = Field(
        None,
        description="Applicable NBFC layers: ['NBFC-BL', 'NBFC-ML', 'NBFC-UL', 'NBFC-TL']. None means all layers."
    )
    deposit_status: Optional[str] = Field(
        None,
        description="'DEPOSIT_TAKING_ONLY', 'NON_DEPOSIT_ONLY', or 'ALL'"
    )
    min_asset_size_cr: Optional[float] = Field(
        None,
        description="Minimum asset size in ₹ Cr for this requirement to trigger"
    )
    max_asset_size_cr: Optional[float] = Field(
        None,
        description="Maximum asset size in ₹ Cr"
    )
    requires_digital_lending: Optional[bool] = Field(
        None,
        description="If True, only applies if NBFC conducts digital lending"
    )
    requires_lsp_usage: Optional[bool] = Field(
        None,
        description="If True, applies specifically if NBFC engages Lending Service Providers"
    )
    relevant_products: Optional[List[str]] = Field(
        None,
        description="Product lines triggering this clause, e.g. ['personal_loan', 'gold_loan']"
    )
    relevant_activities: Optional[List[str]] = Field(
        None,
        description="Business activities triggering this clause, e.g. ['loan_disbursal', 'outsourcing']"
    )
    exemptions: Optional[List[str]] = Field(
        default_factory=list,
        description="Specific exclusions, e.g. 'P2P platforms', 'Housing Finance Companies'"
    )


class RegulatoryClause(BaseModel):
    """
    An individual clause or section of an RBI regulatory notification.
    """
    clause_id: str = Field(..., description="Unique ID for tracing, e.g. 'DLG-2022-C3.1'")
    clause_number: str = Field(..., description="Clause number as written in circular, e.g. 'Clause 3.1'")
    heading: str = Field(..., description="Section title or topic")
    text: str = Field(..., description="Verbatim or authoritative source text of the regulatory requirement")
    criteria: ApplicabilityCriteria = Field(
        default_factory=ApplicabilityCriteria,
        description="Specific conditions that trigger applicability for this clause"
    )
    affected_business_areas: List[str] = Field(
        default_factory=list,
        description="Areas affected: 'PRODUCTS', 'POLICIES', 'INTERNAL_CONTROLS', 'SOFTWARE_SYSTEMS', 'VENDORS_AND_LSPS', 'CUSTOMER_JOURNEYS', 'REPORTING_PROCESSES'"
    )
    default_severity: str = Field(
        "MEDIUM",
        description="Baseline risk/impact severity: 'HIGH', 'MEDIUM', 'LOW'"
    )
    recommended_action_templates: List[str] = Field(
        default_factory=list,
        description="Templates for practical remediation actions for compliance officers"
    )


class RegulatoryDocument(BaseModel):
    """
    A full RBI Master Direction, Circular, or Guidelines document.
    """
    id: str = Field(..., description="Unique regulation ID, e.g. 'RBI-2022-23-111'")
    circular_number: str = Field(..., description="Official RBI reference, e.g. 'RBI/2022-23/111 DOR.CRE.REC.66/21.07.001/2022-23'")
    title: str = Field(..., description="Official title of the regulatory circular")
    issuing_authority: str = Field("Reserve Bank of India (RBI)", description="Issuing regulator")
    department: str = Field("Department of Regulation", description="RBI department")
    issue_date: str = Field(..., description="Date of issuance in YYYY-MM-DD")
    effective_date: str = Field(..., description="Date when enforcement starts in YYYY-MM-DD")
    summary: str = Field(..., description="High-level plain English summary of regulatory intent")
    source_url: Optional[str] = Field(None, description="Official RBI circular URL")
    is_sample_data: bool = Field(
        False, 
        description="MANDATORY SAFETY FLAG: True if this is demonstration/sample data, False only for verified RBI text"
    )
    document_scope_criteria: ApplicabilityCriteria = Field(
        default_factory=ApplicabilityCriteria,
        description="Top-level scope criteria applicable to the document as a whole"
    )
    clauses: List[RegulatoryClause] = Field(
        default_factory=list,
        description="List of specific enforceable clauses contained in this regulation"
    )
