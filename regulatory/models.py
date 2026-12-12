from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RegulationType(str, Enum):
    circular = "circular"
    master_direction = "master_direction"
    faq = "faq"


class RegulationStatus(str, Enum):
    active = "active"
    superseded = "superseded"
    withdrawn = "withdrawn"


class IngestionStatus(str, Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class IngestionStage(str, Enum):
    fetch = "fetch"
    normalize_ocr = "normalize/OCR"
    version = "version"
    extract_obligations = "extract obligations"
    index = "index"


class SourceSpan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: int = Field(ge=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_order(self) -> "SourceSpan":
        if self.char_end <= self.char_start:
            raise ValueError("char_end must be greater than char_start")
        return self


class RegulationVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    document_version_id: str
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: RegulationStatus = RegulationStatus.active
    previous_version: int | None = Field(default=None, ge=1)
    superseded_by: int | None = Field(default=None, ge=1)
    created_at: datetime = Field(default_factory=utc_now)


class Regulation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    document_type: RegulationType
    source: str
    source_url: str | None = None
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    version: int = Field(ge=1)
    status: RegulationStatus = RegulationStatus.active
    publication_date: date | None = None
    topic: str | None = None
    nbfc_layer: list[str] = Field(default_factory=list)
    previous_version: int | None = None
    superseded_by: int | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class Obligation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    regulation_id: str
    clause_id: str
    text: str
    source_span: SourceSpan
    products: list[str] = Field(default_factory=list)
    journeys: list[str] = Field(default_factory=list)
    data_elements: list[str] = Field(default_factory=list)
    customer_types: list[str] = Field(default_factory=list)
    nbfc_layers: list[str] = Field(default_factory=list)
    outsourcing_relevant: bool = False
    scope_confirmed: bool = False
    required_action: str | None = None
    deadline: date | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class RegulationClause(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    regulation_id: str
    text: str
    source_span: SourceSpan
    obligations: list[Obligation] = Field(default_factory=list)


class IngestionProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stages: dict[IngestionStage, int] = Field(default_factory=dict)


class IngestionJob(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str
    tenant_id: str
    status: IngestionStatus = IngestionStatus.queued
    current_stage: IngestionStage | None = None
    progress: IngestionProgress = Field(default_factory=IngestionProgress)
    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error: str | None = None
    result_id: str | None = None
    idempotency_key: str | None = None
    source_url: str | None = None
    source_id: str | None = None
    upload_name: str | None = None


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    tenant_id: str
    event_type: str
    resource_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    payload: dict[str, Any] = Field(default_factory=dict)


class IngestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_url: HttpUrl | None = None
    source_id: str | None = Field(default=None, min_length=1, max_length=200)

    def model_post_init(self, __context: Any) -> None:
        if (self.source_url is None) == (self.source_id is None):
            raise ValueError("Provide exactly one of source_url or source_id")


class RegulationListResponse(BaseModel):
    items: list[Regulation]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    total: int = Field(ge=0)


class PaginatedResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    items: list[Any]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    total: int = Field(ge=0)


class IngestionJobResponse(BaseModel):
    job_id: str
    status_url: str | None = None
    status: IngestionStatus
    current_stage: IngestionStage | None = None
    progress: IngestionProgress
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error: str | None = None


class JobStatus(str, Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class JobType(str, Enum):
    ingestion = "ingestion"
    compliance_check = "compliance_check"


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str
    tenant_id: str
    job_type: JobType
    status: JobStatus = JobStatus.queued
    current_stage: str | None = None
    progress: dict[str, int] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    result_id: str | None = None
    error: str | None = None


class JobResponse(BaseModel):
    job_id: str
    job_type: JobType
    status: JobStatus
    current_stage: str | None = None
    progress: dict[str, int] = Field(default_factory=dict)
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    result_id: str | None = None
    error: str | None = None


class APIErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class APIError(BaseModel):
    error: APIErrorDetail
