from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class ChangeCategory(str, Enum):
    NEW_OBLIGATION = "NEW_OBLIGATION"
    PROHIBITED_ACTION = "PROHIBITED_ACTION"
    THRESHOLD_CHANGE = "THRESHOLD_CHANGE"
    MODALITY_CHANGE = "MODALITY_CHANGE"
    DEFINITION_CHANGE = "DEFINITION_CHANGE"
    RELAXATION_OR_REMOVAL = "RELAXATION_OR_REMOVAL"
    DEADLINE_CHANGE = "DEADLINE_CHANGE"
    REPORTING_REQUIREMENT = "REPORTING_REQUIREMENT"


class ModalityShift(str, Enum):
    DISCRETIONARY_TO_MANDATORY = "DISCRETIONARY_TO_MANDATORY"
    MANDATORY_TO_DISCRETIONARY = "MANDATORY_TO_DISCRETIONARY"
    NEW_MANDATORY = "NEW_MANDATORY"
    PROHIBITION = "PROHIBITION"
    RELAXED = "RELAXED"
    UNCHANGED = "UNCHANGED"


class SemanticDiffItemSchema(BaseModel):
    change_category: ChangeCategory = Field(default=ChangeCategory.NEW_OBLIGATION)
    modality_shift: ModalityShift = Field(default=ModalityShift.UNCHANGED)
    clause_reference: str = Field(default="General", description="The legal reference (e.g., Chapter III, Clause 3(a))")
    title: str = Field(default="Regulatory Change", description="Short human-readable title of the change")
    summary: str = Field(default="", description="Clear explanation of what changed in obligations")
    details: dict[str, Any] = Field(default_factory=dict, description="Structured parameters such as old_value, new_value, affected_entities, deadlines")
    base_text_span: Optional[str] = Field(default=None, description="Exact cited span from base version")
    base_page: Optional[int] = Field(default=None, description="Page number in base version")
    base_char_start: Optional[int] = None
    base_char_end: Optional[int] = None
    new_text_span: str = Field(default="", description="Exact cited span from new version")
    new_page: int = Field(default=1, description="Page number in new version")
    new_char_start: Optional[int] = None
    new_char_end: Optional[int] = None
    confidence_score: float = Field(default=0.95, ge=0.0, le=1.0)
    requires_human_review: bool = False


class SemanticDiffResponse(BaseModel):
    job_id: int
    base_version_id: int
    new_version_id: int
    status: str
    total_changes: int
    model_used: str
    changes: list[SemanticDiffItemSchema]
