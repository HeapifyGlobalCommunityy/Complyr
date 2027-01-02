from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from .adapters import AgentUnavailable, InvalidAgentOutput
from .service import OrchestrationService

router = APIRouter(prefix="/v1/orchestration", tags=["orchestration"])


def get_service(request: Request) -> OrchestrationService:
    service = getattr(request.app.state, "orchestration_service", None)
    if service is None:
        raise HTTPException(503, "orchestration service is not initialized")
    return service


class DocumentIn(BaseModel):
    """Fields IngestionAdapter and publish_node require; other fields (semantic_changes, valid, ...) pass through."""
    model_config = ConfigDict(extra="allow")
    document_id: int | str
    version_id: int | str
    title: str
    content_hash: str
    artifact_ref: str


class ChangeEventIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    event_id: str  # used for the assessment idempotency key


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str  # must equal tenant_id (tenant boundary)


class StartRegulatory(BaseModel):
    document: DocumentIn
    previous_document: dict | None = None
    run_async: bool = False
    dispatch_targets: list[dict] = Field(default_factory=list)


class StartAssessment(BaseModel):
    tenant_id: str | None = None
    event: ChangeEventIn
    profile: ProfileIn
    regulation: dict  # validated by the Applicability agent's RegulatoryDocument model
    run_async: bool = False


class ResumeRequest(BaseModel):
    decision: str
    reviewer_id: str
    reviewer_role: str
    comments: str = ""


class PersistedAssessmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    regulatory_workflow_id: str = Field(min_length=1)
    regulation: dict


class SubscriptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class RegulatoryInputRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    regulation: dict


def get_profiles(request: Request):
    repository = getattr(request.app.state, "profile_repo", None)
    if repository is None:
        raise HTTPException(503, "tenant profile repository is not initialized")
    return repository


def actor(request: Request) -> str:
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(401, "authenticated tenant API key required")
    return tenant_id


def regulatory_operator(request: Request) -> str:
    """Global regulatory operations require an explicitly provisioned ingestion writer.

    The shared middleware still enforces the route's orchestration read/write scope.
    This is operator API-key authorization, not verified human OIDC identity.
    """
    tenant = actor(request)
    if "ingestion:write" not in set(getattr(request.state, "scopes", ()) or ()):
        raise HTTPException(403, "Global regulatory operations require ingestion:write")
    return tenant


def _global_regulatory_run(service, workflow_id):
    run = service.status(workflow_id, "")
    if not run or run["graph"] != "regulatory":
        raise HTTPException(404, "Global regulatory run not found")
    return run


def _raise_http(exc: Exception):
    if isinstance(exc, PermissionError):
        raise HTTPException(403, str(exc)) from exc
    if isinstance(exc, KeyError):
        raise HTTPException(404, str(exc)) from exc
    if isinstance(exc, (ValueError, InvalidAgentOutput)):
        raise HTTPException(422, str(exc)) from exc
    if isinstance(exc, AgentUnavailable):
        raise HTTPException(502, str(exc)) from exc
    raise HTTPException(500, f"Workflow execution failed: {exc}") from exc


@router.post("/regulatory")
def start_regulatory(
    body: StartRegulatory,
    background_tasks: BackgroundTasks,
    _: str = Depends(regulatory_operator),
    service: OrchestrationService = Depends(get_service),
):
    try:
        result = service.start_regulatory(
            body.document.model_dump(), body.previous_document,
            dispatch_targets=body.dispatch_targets, run_async=body.run_async,
        )
        if body.run_async and result and result.get("status") == "RUNNING":
            background_tasks.add_task(service.execute_background, result["workflow_id"], None)
        return result
    except Exception as exc:
        _raise_http(exc)


@router.get("/regulatory/runs")
def list_regulatory_runs(
    status: str | None = Query(None), limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0), _: str = Depends(regulatory_operator),
    service: OrchestrationService = Depends(get_service),
):
    runs = service.list_runs(tenant_id="", graph="regulatory", status=status, limit=limit, offset=offset)
    return {"runs": runs, "count": len(runs)}


@router.get("/regulatory/runs/{workflow_id}")
def regulatory_status(workflow_id: str, _: str = Depends(regulatory_operator),
                      service: OrchestrationService = Depends(get_service)):
    return _global_regulatory_run(service, workflow_id)


@router.get("/regulatory/runs/{workflow_id}/history")
def regulatory_history(workflow_id: str, _: str = Depends(regulatory_operator),
                       service: OrchestrationService = Depends(get_service)):
    _global_regulatory_run(service, workflow_id)
    # Global events historically use NULL or empty tenant IDs; access is guarded
    # by the exact global regulatory run above, never by a caller's tenant header.
    return service.history(workflow_id)


@router.put("/regulatory/runs/{workflow_id}/assessment-input")
def register_assessment_input(workflow_id: str, body: RegulatoryInputRequest, background_tasks: BackgroundTasks,
                              operator: str = Depends(regulatory_operator),
                              service: OrchestrationService = Depends(get_service)):
    try:
        value = service.register_regulation(workflow_id, body.regulation, operator)
        run = service.status(workflow_id, "")
        event_id = run["result"]["verified_change_event"]["event_id"]
        background_tasks.add_task(service.drain_dispatches, event_id)
        return {k: v for k, v in value.items() if k != "payload_json"}
    except Exception as exc:
        _raise_http(exc)


@router.get("/regulatory/runs/{workflow_id}/assessment-input")
def assessment_input(workflow_id: str, _: str = Depends(regulatory_operator),
                     service: OrchestrationService = Depends(get_service)):
    _global_regulatory_run(service, workflow_id)
    value = service.store.registered_regulation(workflow_id)
    if value is None:
        raise HTTPException(404, "Source-bound regulatory input is not registered")
    return {k: v for k, v in value.items() if k != "payload_json"}


@router.post("/regulatory/runs/{workflow_id}/assessment-input/propose")
async def propose_assessment_input(workflow_id: str, _: str = Depends(regulatory_operator),
                                   service: OrchestrationService = Depends(get_service)):
    from .regulatory_metadata import propose_metadata
    from .tenant_integration import validated_source
    try:
        event, document = validated_source(service.status(workflow_id, ""))
        proposal = await propose_metadata(event, document)
        service.store.append_event(workflow_id, None, "regulatory_input.proposed", proposal)
        return proposal
    except Exception as exc:
        _raise_http(exc)


@router.post("/regulatory/runs/{workflow_id}/retry")
def retry_regulatory(workflow_id: str, _: str = Depends(regulatory_operator),
                     service: OrchestrationService = Depends(get_service)):
    _global_regulatory_run(service, workflow_id)
    try:
        return service.retry(workflow_id, "")
    except Exception as exc:
        _raise_http(exc)


@router.post("/regulatory/runs/{workflow_id}/resume")
def resume_regulatory(workflow_id: str, body: ResumeRequest, _: str = Depends(regulatory_operator),
                      service: OrchestrationService = Depends(get_service)):
    _global_regulatory_run(service, workflow_id)
    try:
        return service.resume(workflow_id, {**body.model_dump(), "authenticated": True}, "")
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        _raise_http(exc)


@router.post("/assessments")
def start_assessment(
    body: StartAssessment,
    background_tasks: BackgroundTasks,
    tenant: str | None = Depends(actor),
    service: OrchestrationService = Depends(get_service),
):
    if body.tenant_id is not None and tenant != body.tenant_id:
        raise HTTPException(403, "tenant boundary mismatch")
    try:
        result = service.start_assessment(
            tenant, body.event.model_dump(), body.profile.model_dump(), body.regulation, run_async=body.run_async
        )
        if body.run_async and result and result.get("status") == "RUNNING":
            background_tasks.add_task(service.execute_background, result["workflow_id"], tenant)
        return result
    except Exception as exc:
        _raise_http(exc)


@router.put("/profile")
def save_profile(body: ProfileIn, tenant: str = Depends(actor), profiles=Depends(get_profiles)):
    from .tenant_integration import validate_profile
    try:
        value = validate_profile(tenant, body.model_dump())
        profiles.set_profile(tenant, value)
        return value
    except Exception as exc:
        _raise_http(exc)


@router.get("/profile")
def get_profile(tenant: str = Depends(actor), profiles=Depends(get_profiles)):
    value = profiles.get_profile(tenant)
    if value is None:
        raise HTTPException(404, "Saved NBFC profile not found")
    return value


@router.put("/subscription")
def subscribe(body: SubscriptionRequest, tenant: str = Depends(actor), profiles=Depends(get_profiles),
              service: OrchestrationService = Depends(get_service)):
    try:
        return service.subscribe(tenant, body.enabled, profiles)
    except Exception as exc:
        _raise_http(exc)


@router.get("/subscription")
def subscription(tenant: str = Depends(actor), service: OrchestrationService = Depends(get_service)):
    return service.store.subscription(tenant) or {"tenant_id": tenant, "enabled": False}


@router.post("/assessments/from-regulatory", status_code=202)
def assess_published_change(body: PersistedAssessmentRequest, background_tasks: BackgroundTasks,
                            tenant: str = Depends(actor), profiles=Depends(get_profiles),
                            service: OrchestrationService = Depends(get_service)):
    try:
        event_id = service.enqueue_persisted_assessment(
            tenant, body.regulatory_workflow_id, body.regulation, profiles)
        # Durable outbox is committed before scheduling. Beat can recover if this
        # in-process notification is lost; it is not the persistence mechanism.
        background_tasks.add_task(service.drain_dispatches, event_id, tenant)
        return {"event_id": event_id, "dispatch": service.dispatch_status(event_id, tenant)}
    except Exception as exc:
        _raise_http(exc)


@router.get("/runs")
def list_runs(
    graph: str | None = Query(None, pattern="^(regulatory|assessment)$"),
    status: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    tenant: str | None = Depends(actor),
    service: OrchestrationService = Depends(get_service),
):
    runs = service.list_runs(tenant_id=tenant, graph=graph, status=status, limit=limit, offset=offset)
    return {"runs": runs, "count": len(runs)}


@router.get("/reviews/pending")
def pending_reviews(tenant: str | None = Depends(actor), service: OrchestrationService = Depends(get_service)):
    return {"reviews": service.pending_reviews(tenant)}


@router.get("/runs/{workflow_id}")
def status(workflow_id: str, tenant: str | None = Depends(actor),
           service: OrchestrationService = Depends(get_service)):
    value = service.status(workflow_id, tenant)
    if not value:
        raise HTTPException(404, "run not found")
    return value


@router.get("/runs/{workflow_id}/history")
def history(workflow_id: str, tenant: str | None = Depends(actor),
            service: OrchestrationService = Depends(get_service)):
    return service.history(workflow_id, tenant)


@router.post("/runs/{workflow_id}/retry")
def retry(workflow_id: str, tenant: str | None = Depends(actor),
          service: OrchestrationService = Depends(get_service)):
    try:
        return service.retry(workflow_id, tenant)
    except Exception as exc:
        _raise_http(exc)


@router.post("/runs/{workflow_id}/resume")
def resume(workflow_id: str, body: ResumeRequest, tenant: str | None = Depends(actor),
           service: OrchestrationService = Depends(get_service)):
    try:
        return service.resume(workflow_id, {**body.model_dump(), "authenticated": True}, tenant)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        _raise_http(exc)


@router.get("/events/{event_id}/dispatch")
def dispatch_status(event_id: str, tenant: str = Depends(actor),
                    service: OrchestrationService = Depends(get_service)):
    return service.dispatch_status(event_id, tenant)


@router.post("/events/{event_id}/dispatch/retry")
def retry_dispatch(event_id: str, tenant: str = Depends(actor),
                   service: OrchestrationService = Depends(get_service)):
    return service.drain_dispatches(event_id, tenant)
