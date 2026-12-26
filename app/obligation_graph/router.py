"""FastAPI routers for the Canonical Obligation Graph (/v1/graph) & Compliance Fabric (/v1/fabric)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select

from app.db import SessionLocal, tenant_session

from .models import (
    FabricApproval,
    FabricConsentLog,
    FabricDataFlow,
    FabricJourney,
    FabricPolicy,
    FabricTicket,
    FabricVendor,
)
from .schemas import (
    ApprovalCreate,
    ApprovalResponse,
    ConsentLogCreate,
    ConsentLogResponse,
    DataFlowCreate,
    DataFlowResponse,
    EdgeCreate,
    EdgeResponse,
    FabricSnapshotResponse,
    JourneyCreate,
    JourneyResponse,
    NodeCreate,
    NodeResponse,
    NodeType,
    ObligationChainResponse,
    PolicyCreate,
    PolicyResponse,
    TicketCreate,
    TicketResponse,
    TicketStatusUpdate,
    VendorCreate,
    VendorResponse,
)
from .service import (
    GraphNotFoundError,
    append_approval,
    append_consent_log,
    create_data_flow,
    create_or_update_node,
    create_ticket,
    get_fabric_snapshot,
    get_node,
    get_obligation_chain,
    link_nodes,
    list_nodes,
    update_ticket_status,
    upsert_journey,
    upsert_policy,
    upsert_vendor,
)

graph_router = APIRouter(prefix="/v1/graph", tags=["Obligation Graph"])
fabric_router = APIRouter(prefix="/v1/fabric", tags=["Compliance Fabric"])


def _tenant_id(request: Request) -> str:
    tid = getattr(request.state, "tenant_id", None)
    if not isinstance(tid, str) or not tid.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant context required")
    return tid.strip()


# ------------------------------------------------------------------------------
# Obligation Graph Endpoints
# ------------------------------------------------------------------------------


@graph_router.post("/nodes", response_model=NodeResponse, status_code=201)
def upsert_node_endpoint(payload: NodeCreate, request: Request, canonical: bool = Query(default=False)):
    tenant_id = _tenant_id(request)
    if canonical:
        scopes = set(getattr(request.state, "scopes", None) or getattr(request.state, "api_key_scopes", None) or ())
        if "ingestion:write" not in scopes:
            raise HTTPException(
                status_code=403,
                detail="Creating or updating canonical regulatory nodes requires 'ingestion:write' scope",
            )
    try:
        with tenant_session(tenant_id, session_factory=SessionLocal) as session:
            node = create_or_update_node(session, tenant_id, payload, canonical=canonical)
            return NodeResponse.model_validate(node)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@graph_router.get("/nodes", response_model=list[NodeResponse])
def list_nodes_endpoint(
    request: Request,
    node_type: NodeType | None = Query(default=None),
    include_canonical: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        nodes = list_nodes(session, tenant_id, node_type=node_type, include_canonical=include_canonical, limit=limit)
        return [NodeResponse.model_validate(n) for n in nodes]


@graph_router.get("/nodes/{node_id}", response_model=NodeResponse)
def get_node_endpoint(node_id: str, request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        node = get_node(session, tenant_id, node_id)
        if node is None:
            raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found")
        return NodeResponse.model_validate(node)


@graph_router.post("/edges", response_model=EdgeResponse, status_code=201)
def link_nodes_endpoint(payload: EdgeCreate, request: Request):
    tenant_id = _tenant_id(request)
    try:
        with tenant_session(tenant_id, session_factory=SessionLocal) as session:
            edge = link_nodes(session, tenant_id, payload)
            return EdgeResponse.model_validate(edge)
    except GraphNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@graph_router.get("/obligations/{obligation_id}/chain", response_model=ObligationChainResponse)
def get_obligation_chain_endpoint(obligation_id: str, request: Request):
    tenant_id = _tenant_id(request)
    try:
        with tenant_session(tenant_id, session_factory=SessionLocal) as session:
            return get_obligation_chain(session, tenant_id, obligation_id)
    except GraphNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ------------------------------------------------------------------------------
# Living Compliance Fabric Endpoints
# ------------------------------------------------------------------------------


@fabric_router.get("/snapshot", response_model=FabricSnapshotResponse)
def fabric_snapshot_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        return get_fabric_snapshot(session, tenant_id)


@fabric_router.post("/policies", response_model=PolicyResponse, status_code=201)
def upsert_policy_endpoint(payload: PolicyCreate, request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        return PolicyResponse.model_validate(upsert_policy(session, tenant_id, payload))


@fabric_router.get("/policies", response_model=list[PolicyResponse])
def list_policies_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        rows = session.scalars(select(FabricPolicy).where(FabricPolicy.tenant_id == tenant_id)).all()
        return [PolicyResponse.model_validate(r) for r in rows]


@fabric_router.post("/journeys", response_model=JourneyResponse, status_code=201)
def upsert_journey_endpoint(payload: JourneyCreate, request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        return JourneyResponse.model_validate(upsert_journey(session, tenant_id, payload))


@fabric_router.get("/journeys", response_model=list[JourneyResponse])
def list_journeys_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        rows = session.scalars(select(FabricJourney).where(FabricJourney.tenant_id == tenant_id)).all()
        return [JourneyResponse.model_validate(r) for r in rows]


@fabric_router.post("/vendors", response_model=VendorResponse, status_code=201)
def upsert_vendor_endpoint(payload: VendorCreate, request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        return VendorResponse.model_validate(upsert_vendor(session, tenant_id, payload))


@fabric_router.get("/vendors", response_model=list[VendorResponse])
def list_vendors_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        rows = session.scalars(select(FabricVendor).where(FabricVendor.tenant_id == tenant_id)).all()
        return [VendorResponse.model_validate(r) for r in rows]


@fabric_router.post("/consents", response_model=ConsentLogResponse, status_code=201)
def append_consent_endpoint(payload: ConsentLogCreate, request: Request):
    tenant_id = _tenant_id(request)
    try:
        with tenant_session(tenant_id, session_factory=SessionLocal) as session:
            return ConsentLogResponse.model_validate(append_consent_log(session, tenant_id, payload))
    except GraphNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@fabric_router.get("/consents", response_model=list[ConsentLogResponse])
def list_consents_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        rows = session.scalars(select(FabricConsentLog).where(FabricConsentLog.tenant_id == tenant_id)).all()
        return [ConsentLogResponse.model_validate(r) for r in rows]


@fabric_router.post("/data-flows", response_model=DataFlowResponse, status_code=201)
def create_data_flow_endpoint(payload: DataFlowCreate, request: Request):
    tenant_id = _tenant_id(request)
    try:
        with tenant_session(tenant_id, session_factory=SessionLocal) as session:
            return DataFlowResponse.model_validate(create_data_flow(session, tenant_id, payload))
    except GraphNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@fabric_router.get("/data-flows", response_model=list[DataFlowResponse])
def list_data_flows_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        rows = session.scalars(select(FabricDataFlow).where(FabricDataFlow.tenant_id == tenant_id)).all()
        return [DataFlowResponse.model_validate(r) for r in rows]


@fabric_router.post("/tickets", response_model=TicketResponse, status_code=201)
def create_ticket_endpoint(payload: TicketCreate, request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        return TicketResponse.model_validate(create_ticket(session, tenant_id, payload))


@fabric_router.get("/tickets", response_model=list[TicketResponse])
def list_tickets_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        rows = session.scalars(select(FabricTicket).where(FabricTicket.tenant_id == tenant_id)).all()
        return [TicketResponse.model_validate(r) for r in rows]


@fabric_router.patch("/tickets/{ticket_id}", response_model=TicketResponse)
def update_ticket_endpoint(ticket_id: str, payload: TicketStatusUpdate, request: Request):
    tenant_id = _tenant_id(request)
    try:
        with tenant_session(tenant_id, session_factory=SessionLocal) as session:
            return TicketResponse.model_validate(update_ticket_status(session, tenant_id, ticket_id, payload.status))
    except GraphNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@fabric_router.post("/approvals", response_model=ApprovalResponse, status_code=201)
def append_approval_endpoint(payload: ApprovalCreate, request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        return ApprovalResponse.model_validate(append_approval(session, tenant_id, payload))


@fabric_router.get("/approvals", response_model=list[ApprovalResponse])
def list_approvals_endpoint(request: Request):
    tenant_id = _tenant_id(request)
    with tenant_session(tenant_id, session_factory=SessionLocal) as session:
        rows = session.scalars(select(FabricApproval).where(FabricApproval.tenant_id == tenant_id)).all()
        return [ApprovalResponse.model_validate(r) for r in rows]
