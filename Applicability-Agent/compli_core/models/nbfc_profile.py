"""
NBFC Profile Data Model
Represents an Indian Non-Banking Financial Company's operational and regulatory attributes.
"""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field


class NBFCProfile(BaseModel):
    """
    Profile of an NBFC under RBI Scale Based Regulation (SBR) framework.
    """
    id: str = Field(..., description="Unique identifier for the NBFC, e.g. 'nbfc-001'")
    name: str = Field(..., description="Registered legal name of the NBFC")
    registration_number: Optional[str] = Field(None, description="RBI Certificate of Registration (CoR) number")
    
    # Scale Based Regulation (SBR) Layer: Base Layer, Middle Layer, Upper Layer, Top Layer
    layer: Optional[str] = Field(
        None, 
        description="RBI SBR Layer: 'NBFC-BL' (Base), 'NBFC-ML' (Middle), 'NBFC-UL' (Upper), 'NBFC-TL' (Top)"
    )
    
    # Deposit status
    is_deposit_taking: Optional[bool] = Field(
        None, 
        description="Whether the NBFC accepts public deposits (NBFC-D) or not (NBFC-ND)"
    )
    
    # Asset size in Indian Crores (₹ Cr)
    asset_size_cr: Optional[float] = Field(
        None, 
        description="Total asset size in ₹ Crores (e.g. 500.0 for ₹500 Cr)"
    )
    
    # Core products offered
    products_offered: List[str] = Field(
        default_factory=list,
        description="Loan products, e.g. ['personal_loan', 'gold_loan', 'msme_loan', 'vehicle_loan', 'housing_loan']"
    )
    
    # Digital operations & third-party reliance
    digital_lending_enabled: Optional[bool] = Field(
        None, 
        description="Whether the NBFC originates, underwrites, or disburses loans via digital platforms or apps"
    )
    uses_lending_service_providers: Optional[bool] = Field(
        None, 
        description="Whether the NBFC partners with third-party Lending Service Providers (LSPs) or DLAs"
    )
    
    # Target borrower demographics
    customer_types: List[str] = Field(
        default_factory=list,
        description="Target borrower segment: 'retail', 'msme', 'corporate', 'rural', 'agriculture'"
    )
    
    # Geographic footprint
    geographies: List[str] = Field(
        default_factory=list,
        description="Operational regions: 'pan_india', 'north', 'south', 'east', 'west', 'rural_tier_3_4'"
    )
    
    # Specific business activities
    business_activities: List[str] = Field(
        default_factory=list,
        description="Key activities, e.g. ['loan_disbursal', 'factoring', 'peer_to_peer', 'microfinance', 'account_aggregator']"
    )
    
    # Extra metadata or custom attributes
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Additional context, e.g. lead source, board composition, existing compliance systems"
    )

    def is_complete(self) -> tuple[bool, List[str]]:
        """
        Validates if critical regulatory profiling fields are present.
        Returns (is_complete, list_of_missing_field_names).
        """
        missing = []
        if self.layer is None:
            missing.append("layer (Base, Middle, Upper, or Top layer)")
        if self.is_deposit_taking is None:
            missing.append("is_deposit_taking (Deposit vs Non-Deposit status)")
        if self.asset_size_cr is None:
            missing.append("asset_size_cr (Total asset size in ₹ Crores)")
        if self.digital_lending_enabled is None:
            missing.append("digital_lending_enabled (Whether digital lending apps are operated)")
        if self.uses_lending_service_providers is None:
            missing.append("uses_lending_service_providers (Whether 3rd-party LSPs/sourcing partners are used)")
        return (len(missing) == 0, missing)
