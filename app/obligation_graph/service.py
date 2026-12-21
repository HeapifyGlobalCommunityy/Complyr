"""Service layer for the Canonical Obligation Graph & Compliance Fabric."""
from __future__ import annotations

import hashlib
import json
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .models import (
    CANONICAL_TENANT_ID,
    FabricApproval,
    FabricConsentLog,
    FabricDataFlow,
    FabricJourney,
    FabricPolicy,
    FabricTicket,
    FabricVendor,
    GraphEdge,
    GraphNode,
)
from .schemas import (
    ApprovalCreate,
    ConsentLogCreate,
    DataFlowCreate,
    EdgeCreate,
    EdgeResponse,
    FabricSnapshotResponse,
    JourneyCreate,
    NodeCreate,
    NodeResponse,
    NodeType,
    OBLIGATION_CHAIN_NODE_TYPES,
    ObligationChainResponse,
    PolicyCreate,
    TicketCreate,
    TicketStatus,
    VendorCreate,
)

_NODE_PREFIX: dict[NodeType, str] = {
    NodeType.OBLIGATION: "OBL",
    NodeType.APPLIES_TO: "APP",
    NodeType.CONTROL: "CTL",
    NodeType.EVIDENCE: "EVD",
    NodeType.OWNER: "OWN",
    NodeType.SYSTEM: "SYS",
    NodeType.RISK: "RSK",
    NodeType.DEADLINE: "DLN",
}

INDIA_REGIONS = frozenset({
    "ap-south-1", "ap-south-2", "asia-south1", "asia-south2",
    "centralindia", "southindia", "westindia", "india", "in",
})


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _sha256(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class GraphConflictError(ValueError):
    """Raised when an operation violates uniqueness or canonical immutability."""


class GraphNotFoundError(LookupError):
    """Raised when a requested node/entity does not exist within the tenant boundary."""


# ==============================================================================
# Canonical Obligation Graph
# ==============================================================================


def create_or_update_node(
    session: Session,
    tenant_id: str,
    payload: NodeCreate,
    *,
    canonical: bool = False,
    commit: bool = True,
) -> GraphNode:
    owner_tenant = CANONICAL_TENANT_ID if canonical else tenant_id
    if not owner_tenant or not owner_tenant.strip():
        raise ValueError("tenant_id is required")

    if payload.node_type == NodeType.OBLIGATION and payload.source_char_start is not None and payload.source_char_end is not None:
        if payload.source_char_end < payload.source_char_start:
            raise ValueError("source_char_end cannot be less than source_char_start")

    existing: GraphNode | None = None
    if payload.external_ref:
        existing = session.scalar(
            select(GraphNode).where(
                GraphNode.tenant_id == owner_tenant,
                GraphNode.node_type == payload.node_type.value,
                GraphNode.external_ref == payload.external_ref,
            )
        )

    if existing is not None:
        existing.title = payload.title
        existing.description = payload.description
        existing.source_document_id = payload.source_document_id
        existing.source_version_id = payload.source_version_id
        existing.source_page = payload.source_page
        existing.source_char_start = payload.source_char_start
        existing.source_char_end = payload.source_char_end
        existing.status = payload.status
        existing.risk_severity = payload.risk_severity.value if payload.risk_severity else None
        existing.deadline_date = payload.deadline_date
        existing.confidence = payload.confidence
        existing.requires_human_review = payload.requires_human_review or payload.confidence < 0.80
        existing.attributes = dict(payload.attributes)
        existing.updated_at = _now_utc()
        session.commit() if commit else session.flush()
        session.refresh(existing)
        return existing

    prefix = _NODE_PREFIX[payload.node_type]
    node = GraphNode(
        id=f"{prefix}-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=owner_tenant,
        node_type=payload.node_type.value,
        external_ref=payload.external_ref,
        title=payload.title,
        description=payload.description,
        source_document_id=payload.source_document_id,
        source_version_id=payload.source_version_id,
        source_page=payload.source_page,
        source_char_start=payload.source_char_start,
        source_char_end=payload.source_char_end,
        status=payload.status,
        risk_severity=payload.risk_severity.value if payload.risk_severity else None,
        deadline_date=payload.deadline_date,
        confidence=payload.confidence,
        requires_human_review=payload.requires_human_review or payload.confidence < 0.80,
        attributes=dict(payload.attributes),
        created_at=_now_utc(),
        updated_at=_now_utc(),
    )
    session.add(node)
    session.commit() if commit else session.flush()
    session.refresh(node)
    return node


def get_node(session: Session, tenant_id: str, node_id: str) -> GraphNode | None:
    """Return a node visible to the tenant (own nodes + canonical regulatory nodes)."""
    return session.scalar(
        select(GraphNode).where(
            GraphNode.id == node_id,
            or_(GraphNode.tenant_id == tenant_id, GraphNode.tenant_id == CANONICAL_TENANT_ID),
        )
    )


def list_nodes(
    session: Session,
    tenant_id: str,
    node_type: NodeType | None = None,
    include_canonical: bool = True,
    limit: int = 100,
) -> list[GraphNode]:
    tenants = [tenant_id, CANONICAL_TENANT_ID] if include_canonical else [tenant_id]
    stmt = select(GraphNode).where(GraphNode.tenant_id.in_(tenants))
    if node_type is not None:
        stmt = stmt.where(GraphNode.node_type == node_type.value)
    return list(session.scalars(stmt.order_by(GraphNode.created_at.desc()).limit(limit)).all())


def link_nodes(session: Session, tenant_id: str, payload: EdgeCreate, *, commit: bool = True) -> GraphEdge:
    """Create a directed tenant-scoped edge between two visible nodes."""
    src = get_node(session, tenant_id, payload.from_node_id)
    dst = get_node(session, tenant_id, payload.to_node_id)
    if src is None:
        raise GraphNotFoundError(f"Source node '{payload.from_node_id}' not found")
    if dst is None:
        raise GraphNotFoundError(f"Target node '{payload.to_node_id}' not found")
    if src.id == dst.id:
        raise ValueError("Self-loop edges are not allowed")

    existing = session.scalar(
        select(GraphEdge).where(
            GraphEdge.tenant_id == tenant_id,
            GraphEdge.from_node_id == src.id,
            GraphEdge.to_node_id == dst.id,
            GraphEdge.edge_type == payload.edge_type.value,
        )
    )
    if existing is not None:
        existing.confidence = payload.confidence
        existing.rationale = payload.rationale
        existing.metadata_json = dict(payload.metadata_json)
        session.commit() if commit else session.flush()
        session.refresh(existing)
        return existing

    edge = GraphEdge(
        id=f"EDG-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        from_node_id=src.id,
        to_node_id=dst.id,
        edge_type=payload.edge_type.value,
        confidence=payload.confidence,
        rationale=payload.rationale,
        metadata_json=dict(payload.metadata_json),
        created_at=_now_utc(),
    )
    session.add(edge)
    session.commit() if commit else session.flush()
    session.refresh(edge)
    return edge


def get_obligation_chain(
    session: Session,
    tenant_id: str,
    obligation_id: str,
) -> ObligationChainResponse:
    """Traverse from an OBLIGATION node across all visible edges and report chain completeness."""
    root = get_node(session, tenant_id, obligation_id)
    if root is None or root.node_type != NodeType.OBLIGATION.value:
        raise GraphNotFoundError(f"Obligation '{obligation_id}' not found")

    visited_nodes: dict[str, GraphNode] = {root.id: root}
    collected_edges: dict[str, GraphEdge] = {}
    queue: deque[str] = deque([root.id])

    while queue:
        current_id = queue.popleft()
        edges = session.scalars(
            select(GraphEdge).where(
                GraphEdge.from_node_id == current_id,
                or_(GraphEdge.tenant_id == tenant_id, GraphEdge.tenant_id == CANONICAL_TENANT_ID),
            )
        ).all()
        for edge in edges:
            if edge.id in collected_edges:
                continue
            target = get_node(session, tenant_id, edge.to_node_id)
            if target is None:
                continue
            collected_edges[edge.id] = edge
            if target.id not in visited_nodes:
                visited_nodes[target.id] = target
                queue.append(target.id)

    buckets: dict[str, list[NodeResponse]] = {nt.value: [] for nt in OBLIGATION_CHAIN_NODE_TYPES}
    for node in visited_nodes.values():
        if node.id == root.id:
            continue
        if node.node_type in buckets:
            buckets[node.node_type].append(NodeResponse.model_validate(node))

    missing_links = [
        nt.value
        for nt in OBLIGATION_CHAIN_NODE_TYPES
        if nt != NodeType.OBLIGATION and not buckets[nt.value]
    ]

    return ObligationChainResponse(
        obligation=NodeResponse.model_validate(root),
        applies_to=buckets[NodeType.APPLIES_TO.value],
        controls=buckets[NodeType.CONTROL.value],
        evidence=buckets[NodeType.EVIDENCE.value],
        owners=buckets[NodeType.OWNER.value],
        systems=buckets[NodeType.SYSTEM.value],
        risks=buckets[NodeType.RISK.value],
        deadlines=buckets[NodeType.DEADLINE.value],
        edges=[EdgeResponse.model_validate(e) for e in collected_edges.values()],
        missing_links=missing_links,
        chain_complete=len(missing_links) == 0,
    )


# ==============================================================================
# Living Compliance Fabric
# ==============================================================================


def upsert_policy(session: Session, tenant_id: str, payload: PolicyCreate) -> FabricPolicy:
    existing = session.scalar(
        select(FabricPolicy).where(
            FabricPolicy.tenant_id == tenant_id,
            FabricPolicy.policy_key == payload.policy_key,
            FabricPolicy.version == payload.version,
        )
    )
    if existing is not None:
        existing.title = payload.title
        existing.owner_role = payload.owner_role
        existing.status = payload.status
        existing.document_ref = payload.document_ref
        existing.effective_date = payload.effective_date
        existing.sha256 = payload.sha256
        existing.metadata_json = dict(payload.metadata_json)
        existing.updated_at = _now_utc()
        session.commit()
        session.refresh(existing)
        return existing

    rec = FabricPolicy(
        policy_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        policy_key=payload.policy_key,
        title=payload.title,
        version=payload.version,
        owner_role=payload.owner_role,
        status=payload.status,
        document_ref=payload.document_ref,
        effective_date=payload.effective_date,
        sha256=payload.sha256,
        metadata_json=dict(payload.metadata_json),
        created_at=_now_utc(),
        updated_at=_now_utc(),
    )
    session.add(rec)
    session.commit()
    session.refresh(rec)
    return rec


def upsert_journey(session: Session, tenant_id: str, payload: JourneyCreate) -> FabricJourney:
    existing = session.scalar(
        select(FabricJourney).where(
            FabricJourney.tenant_id == tenant_id,
            FabricJourney.product == payload.product,
            FabricJourney.name == payload.name,
        )
    )
    if existing is not None:
        existing.stage = payload.stage
        existing.owner_role = payload.owner_role
        existing.status = payload.status
        existing.compliance_score = payload.compliance_score
        existing.metadata_json = dict(payload.metadata_json)
        existing.updated_at = _now_utc()
        session.commit()
        session.refresh(existing)
        return existing

    rec = FabricJourney(
        journey_id=f"JRN-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        product=payload.product,
        name=payload.name,
        stage=payload.stage,
        owner_role=payload.owner_role,
        status=payload.status,
        compliance_score=payload.compliance_score,
        metadata_json=dict(payload.metadata_json),
        created_at=_now_utc(),
        updated_at=_now_utc(),
    )
    session.add(rec)
    session.commit()
    session.refresh(rec)
    return rec


def upsert_vendor(session: Session, tenant_id: str, payload: VendorCreate) -> FabricVendor:
    existing = session.scalar(
        select(FabricVendor).where(
            FabricVendor.tenant_id == tenant_id,
            FabricVendor.vendor_key == payload.vendor_key,
        )
    )
    if existing is not None:
        existing.name = payload.name
        existing.vendor_type = payload.vendor_type.value
        existing.risk_tier = payload.risk_tier.value
        existing.data_localization_status = payload.data_localization_status
        existing.attestation_status = payload.attestation_status
        existing.status = payload.status
        existing.metadata_json = dict(payload.metadata_json)
        existing.updated_at = _now_utc()
        session.commit()
        session.refresh(existing)
        return existing

    rec = FabricVendor(
        vendor_id=f"VND-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        vendor_key=payload.vendor_key,
        name=payload.name,
        vendor_type=payload.vendor_type.value,
        risk_tier=payload.risk_tier.value,
        data_localization_status=payload.data_localization_status,
        attestation_status=payload.attestation_status,
        status=payload.status,
        metadata_json=dict(payload.metadata_json),
        created_at=_now_utc(),
        updated_at=_now_utc(),
    )
    session.add(rec)
    session.commit()
    session.refresh(rec)
    return rec


def append_consent_log(session: Session, tenant_id: str, payload: ConsentLogCreate) -> FabricConsentLog:
    if payload.journey_id is not None:
        journey = session.scalar(
            select(FabricJourney).where(
                FabricJourney.journey_id == payload.journey_id,
                FabricJourney.tenant_id == tenant_id,
            )
        )
        if journey is None:
            raise GraphNotFoundError(f"Journey '{payload.journey_id}' not found")

    captured_at = _now_utc()
    consent_id = f"CNS-{uuid.uuid4().hex[:10].upper()}"
    digest = _sha256({
        "consent_id": consent_id,
        "tenant_id": tenant_id,
        "journey_id": payload.journey_id,
        "subject_ref": payload.subject_ref,
        "purpose": payload.purpose,
        "granted": payload.granted,
        "channel": payload.channel,
        "captured_at": captured_at.isoformat(),
    })
    rec = FabricConsentLog(
        consent_id=consent_id,
        tenant_id=tenant_id,
        journey_id=payload.journey_id,
        subject_ref=payload.subject_ref,
        purpose=payload.purpose,
        granted=payload.granted,
        channel=payload.channel,
        artifact_sha256=digest,
        captured_at=captured_at,
        metadata_json=dict(payload.metadata_json),
    )
    session.add(rec)
    session.commit()
    session.refresh(rec)
    return rec


def create_data_flow(session: Session, tenant_id: str, payload: DataFlowCreate) -> FabricDataFlow:
    if payload.vendor_id is not None:
        vendor = session.scalar(
            select(FabricVendor).where(
                FabricVendor.vendor_id == payload.vendor_id,
                FabricVendor.tenant_id == tenant_id,
            )
        )
        if vendor is None:
            raise GraphNotFoundError(f"Vendor '{payload.vendor_id}' not found")

    rec = FabricDataFlow(
        flow_id=f"FLW-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        source_system=payload.source_system,
        destination_system=payload.destination_system,
        vendor_id=payload.vendor_id,
        data_elements=list(payload.data_elements),
        residency_region=payload.residency_region,
        encrypted=payload.encrypted,
        status=payload.status,
        metadata_json=dict(payload.metadata_json),
        created_at=_now_utc(),
        updated_at=_now_utc(),
    )
    session.add(rec)
    session.commit()
    session.refresh(rec)
    return rec


def create_ticket(session: Session, tenant_id: str, payload: TicketCreate) -> FabricTicket:
    rec = FabricTicket(
        ticket_id=f"TCK-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        remediation_id=payload.remediation_id,
        external_system=payload.external_system,
        external_key=payload.external_key,
        title=payload.title,
        owner_role=payload.owner_role,
        status=payload.status.value,
        due_date=payload.due_date,
        metadata_json=dict(payload.metadata_json),
        created_at=_now_utc(),
        updated_at=_now_utc(),
    )
    session.add(rec)
    session.commit()
    session.refresh(rec)
    return rec


def update_ticket_status(session: Session, tenant_id: str, ticket_id: str, status: TicketStatus) -> FabricTicket:
    rec = session.scalar(
        select(FabricTicket).where(
            FabricTicket.ticket_id == ticket_id,
            FabricTicket.tenant_id == tenant_id,
        )
    )
    if rec is None:
        raise GraphNotFoundError(f"Ticket '{ticket_id}' not found")
    rec.status = status.value
    rec.updated_at = _now_utc()
    session.commit()
    session.refresh(rec)
    return rec


def append_approval(session: Session, tenant_id: str, payload: ApprovalCreate) -> FabricApproval:
    decided_at = _now_utc()
    approval_id = f"APR-{uuid.uuid4().hex[:10].upper()}"
    sig = _sha256({
        "approval_id": approval_id,
        "tenant_id": tenant_id,
        "subject_type": payload.subject_type,
        "subject_id": payload.subject_id,
        "reviewer_name": payload.reviewer_name,
        "reviewer_role": payload.reviewer_role,
        "decision": payload.decision.value,
        "comments": payload.comments,
        "decided_at": decided_at.isoformat(),
    })
    rec = FabricApproval(
        approval_id=approval_id,
        tenant_id=tenant_id,
        subject_type=payload.subject_type,
        subject_id=payload.subject_id,
        reviewer_name=payload.reviewer_name,
        reviewer_role=payload.reviewer_role,
        decision=payload.decision.value,
        comments=payload.comments,
        signature_hash=sig,
        decided_at=decided_at,
    )
    session.add(rec)
    session.commit()
    session.refresh(rec)
    return rec


def get_fabric_snapshot(session: Session, tenant_id: str) -> FabricSnapshotResponse:
    obligations = session.scalars(
        select(GraphNode).where(
            GraphNode.node_type == NodeType.OBLIGATION.value,
            or_(GraphNode.tenant_id == tenant_id, GraphNode.tenant_id == CANONICAL_TENANT_ID),
        )
    ).all()
    complete = 0
    for obl in obligations:
        if get_obligation_chain(session, tenant_id, obl.id).chain_complete:
            complete += 1

    at_risk_vendors = session.scalar(
        select(func.count(FabricVendor.vendor_id)).where(
            FabricVendor.tenant_id == tenant_id,
            or_(
                FabricVendor.risk_tier.in_(["HIGH", "CRITICAL"]),
                FabricVendor.data_localization_status != "INDIA_VERIFIED",
                FabricVendor.attestation_status != "VERIFIED",
            ),
        )
    ) or 0

    flows = session.scalars(
        select(FabricDataFlow).where(FabricDataFlow.tenant_id == tenant_id)
    ).all()
    non_india = sum(1 for f in flows if f.residency_region.lower() not in INDIA_REGIONS)

    open_tickets = session.scalar(
        select(func.count(FabricTicket.ticket_id)).where(
            FabricTicket.tenant_id == tenant_id,
            FabricTicket.status.in_(["OPEN", "IN_PROGRESS", "BLOCKED"]),
        )
    ) or 0

    return FabricSnapshotResponse(
        tenant_id=tenant_id,
        obligations_count=len(obligations),
        complete_chains_count=complete,
        incomplete_chains_count=len(obligations) - complete,
        policies_count=session.scalar(select(func.count(FabricPolicy.policy_id)).where(FabricPolicy.tenant_id == tenant_id)) or 0,
        journeys_count=session.scalar(select(func.count(FabricJourney.journey_id)).where(FabricJourney.tenant_id == tenant_id)) or 0,
        vendors_count=session.scalar(select(func.count(FabricVendor.vendor_id)).where(FabricVendor.tenant_id == tenant_id)) or 0,
        at_risk_vendors_count=at_risk_vendors,
        consent_logs_count=session.scalar(select(func.count(FabricConsentLog.consent_id)).where(FabricConsentLog.tenant_id == tenant_id)) or 0,
        data_flows_count=len(flows),
        non_india_data_flows_count=non_india,
        open_tickets_count=open_tickets,
        approvals_count=session.scalar(select(func.count(FabricApproval.approval_id)).where(FabricApproval.tenant_id == tenant_id)) or 0,
    )
