"""Unit, integration, and boundary-case tests for Obligation Graph & Compliance Fabric."""
from __future__ import annotations

import os
import sys
import types
from datetime import date

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool


def _load_obligation_graph_modules():
    """Load app.obligation_graph against an in-memory SQLite Base if psycopg isn't installed."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    # Inject a lightweight app.db stub only if psycopg is missing on host Python
    if "app.db" not in sys.modules:
        try:
            import app.db  # noqa: F401
        except ModuleNotFoundError:
            class _Base(DeclarativeBase):
                pass

            stub = types.ModuleType("app.db")
            stub.Base = _Base
            stub.engine = engine
            stub.SessionLocal = TestingSession
            stub.init_db = lambda: _Base.metadata.create_all(bind=engine)
            sys.modules["app.db"] = stub

    from app.obligation_graph import models, router as og_router, schemas, service

    # Always bind tests to isolated SQLite DB (only the 9 obligation graph / fabric tables)
    og_tables = [
        models.GraphNode.__table__,
        models.GraphEdge.__table__,
        models.FabricPolicy.__table__,
        models.FabricJourney.__table__,
        models.FabricVendor.__table__,
        models.FabricConsentLog.__table__,
        models.FabricDataFlow.__table__,
        models.FabricTicket.__table__,
        models.FabricApproval.__table__,
    ]
    models.Base.metadata.create_all(bind=engine, tables=og_tables)
    return models, schemas, service, og_router, TestingSession, engine, og_tables


MODELS, SCHEMAS, SERVICE, OG_ROUTER, SESSION_FACTORY, ENGINE, OG_TABLES = _load_obligation_graph_modules()


@pytest.fixture()
def session():
    # Clean tables between tests for full isolation
    with ENGINE.begin() as conn:
        for table in reversed(OG_TABLES):
            conn.execute(table.delete())
    db = SESSION_FACTORY()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def client(session):
    OG_ROUTER.SessionLocal = SESSION_FACTORY
    app = FastAPI()

    @app.middleware("http")
    async def inject_tenant(request: Request, call_next):
        tid = request.headers.get("X-Test-Tenant")
        if tid is not None:
            request.state.tenant_id = tid
            raw_scopes = request.headers.get("X-Test-Scopes", "")
            request.state.scopes = {s.strip() for s in raw_scopes.split(",") if s.strip()}
        return await call_next(request)

    app.include_router(OG_ROUTER.graph_router)
    app.include_router(OG_ROUTER.fabric_router)
    return TestClient(app)


# ==============================================================================
# Obligation Graph Tests & Boundary Cases
# ==============================================================================


def test_full_8_hop_obligation_chain_is_complete(session):
    obl = SERVICE.create_or_update_node(
        session,
        "acme",
        SCHEMAS.NodeCreate(
            node_type=SCHEMAS.NodeType.OBLIGATION,
            external_ref="rbi:12957#clause-2",
            title="LSP data localization and due diligence",
            source_document_id=10,
            source_version_id=2,
            source_page=4,
            source_char_start=120,
            source_char_end=340,
        ),
        canonical=True,
    )
    applies = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.APPLIES_TO, external_ref="middle_layer:dla", title="Middle-layer NBFC digital lending"),
    )
    control = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.CONTROL, external_ref="CTRL-DLD-01", title="LSP India Residency Check"),
    )
    evidence = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.EVIDENCE, external_ref="EVD-ATT-01", title="AWS Mumbai Attestation"),
    )
    owner = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.OWNER, external_ref="ROLE-CISO", title="Chief Information Security Officer"),
    )
    system = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.SYSTEM, external_ref="SYS-LOS-01", title="Digital Lending LOS"),
    )
    risk = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.RISK, external_ref="RSK-LOC-01", title="Cross-border PII exposure", risk_severity=SCHEMAS.RiskSeverity.HIGH),
    )
    deadline = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.DEADLINE, external_ref="DLN-2026-11-30", title="Compliance deadline", deadline_date=date(2026, 11, 30)),
    )

    SERVICE.link_nodes(session, "acme", SCHEMAS.EdgeCreate(from_node_id=obl.id, to_node_id=applies.id, edge_type=SCHEMAS.EdgeType.APPLIES_TO))
    SERVICE.link_nodes(session, "acme", SCHEMAS.EdgeCreate(from_node_id=applies.id, to_node_id=control.id, edge_type=SCHEMAS.EdgeType.ENFORCED_BY))
    SERVICE.link_nodes(session, "acme", SCHEMAS.EdgeCreate(from_node_id=control.id, to_node_id=evidence.id, edge_type=SCHEMAS.EdgeType.EVIDENCED_BY))
    SERVICE.link_nodes(session, "acme", SCHEMAS.EdgeCreate(from_node_id=control.id, to_node_id=owner.id, edge_type=SCHEMAS.EdgeType.OWNED_BY))
    SERVICE.link_nodes(session, "acme", SCHEMAS.EdgeCreate(from_node_id=control.id, to_node_id=system.id, edge_type=SCHEMAS.EdgeType.IMPLEMENTED_IN))
    SERVICE.link_nodes(session, "acme", SCHEMAS.EdgeCreate(from_node_id=control.id, to_node_id=risk.id, edge_type=SCHEMAS.EdgeType.CARRIES_RISK))
    SERVICE.link_nodes(session, "acme", SCHEMAS.EdgeCreate(from_node_id=obl.id, to_node_id=deadline.id, edge_type=SCHEMAS.EdgeType.DUE_BY))

    chain = SERVICE.get_obligation_chain(session, "acme", obl.id)
    assert chain.chain_complete is True
    assert chain.missing_links == []
    assert len(chain.controls) == 1
    assert len(chain.evidence) == 1
    assert len(chain.deadlines) == 1
    assert len(chain.edges) == 7

    # Tenant B sees the canonical obligation, NOT Tenant A's private controls/evidence
    chain_b = SERVICE.get_obligation_chain(session, "other-nbfc", obl.id)
    assert chain_b.chain_complete is False
    assert chain_b.controls == []
    assert set(chain_b.missing_links) == {
        "APPLIES_TO", "CONTROL", "EVIDENCE", "OWNER", "SYSTEM", "RISK", "DEADLINE"
    }


def test_graph_boundary_cases(session):
    # Invalid character span rejected
    with pytest.raises(ValueError, match="source_char_end"):
        SERVICE.create_or_update_node(
            session, "acme",
            SCHEMAS.NodeCreate(
                node_type=SCHEMAS.NodeType.OBLIGATION,
                title="Bad span",
                source_char_start=500,
                source_char_end=100,
            ),
        )

    # Low confidence forces human review flag
    low_conf = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.CONTROL, title="Auto-mapped control", confidence=0.799),
    )
    assert low_conf.requires_human_review is True

    # Self-loop edge rejected
    with pytest.raises(ValueError, match="Self-loop"):
        SERVICE.link_nodes(
            session, "acme",
            SCHEMAS.EdgeCreate(from_node_id=low_conf.id, to_node_id=low_conf.id, edge_type=SCHEMAS.EdgeType.DEPENDS_ON),
        )

    # Cross-tenant edge rejected
    other = SERVICE.create_or_update_node(
        session, "other",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.EVIDENCE, title="Secret evidence"),
    )
    with pytest.raises(SERVICE.GraphNotFoundError):
        SERVICE.link_nodes(
            session, "acme",
            SCHEMAS.EdgeCreate(from_node_id=low_conf.id, to_node_id=other.id, edge_type=SCHEMAS.EdgeType.EVIDENCED_BY),
        )

    # Idempotent upsert by (tenant, type, external_ref)
    n1 = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.CONTROL, external_ref="CTRL-X", title="v1"),
    )
    n2 = SERVICE.create_or_update_node(
        session, "acme",
        SCHEMAS.NodeCreate(node_type=SCHEMAS.NodeType.CONTROL, external_ref="CTRL-X", title="v2"),
    )
    assert n1.id == n2.id
    assert n2.title == "v2"


# ==============================================================================
# Compliance Fabric Tests & Snapshot Accuracy
# ==============================================================================


def test_fabric_entities_hashes_isolation_and_snapshot(session):
    pol = SERVICE.upsert_policy(
        session, "acme",
        SCHEMAS.PolicyCreate(policy_key="data-retention", title="Data Retention Policy", version="2.0", owner_role="CISO"),
    )
    pol_updated = SERVICE.upsert_policy(
        session, "acme",
        SCHEMAS.PolicyCreate(policy_key="data-retention", title="Data Retention Policy (Updated)", version="2.0", owner_role="CISO"),
    )
    assert pol.policy_id == pol_updated.policy_id

    journey = SERVICE.upsert_journey(
        session, "acme",
        SCHEMAS.JourneyCreate(product="personal_loan_dla", name="onboarding", compliance_score=82.5),
    )
    vendor_ok = SERVICE.upsert_vendor(
        session, "acme",
        SCHEMAS.VendorCreate(
            vendor_key="lsp-ok", name="Good LSP", risk_tier=SCHEMAS.RiskSeverity.LOW,
            data_localization_status="INDIA_VERIFIED", attestation_status="VERIFIED",
        ),
    )
    vendor_risk = SERVICE.upsert_vendor(
        session, "acme",
        SCHEMAS.VendorCreate(
            vendor_key="lsp-risk", name="Risky LSP", risk_tier=SCHEMAS.RiskSeverity.HIGH,
            data_localization_status="UNKNOWN", attestation_status="PENDING",
        ),
    )

    consent = SERVICE.append_consent_log(
        session, "acme",
        SCHEMAS.ConsentLogCreate(journey_id=journey.journey_id, subject_ref="tok_usr_99", purpose="CIC pull"),
    )
    assert len(consent.artifact_sha256) == 64

    # Cross-tenant consent referencing Tenant A's journey must fail
    with pytest.raises(SERVICE.GraphNotFoundError):
        SERVICE.append_consent_log(
            session, "other",
            SCHEMAS.ConsentLogCreate(journey_id=journey.journey_id, subject_ref="tok_usr_01", purpose="CIC pull"),
        )

    SERVICE.create_data_flow(
        session, "acme",
        SCHEMAS.DataFlowCreate(
            source_system="LOS", destination_system="Good LSP", vendor_id=vendor_ok.vendor_id,
            data_elements=["pan", "bank_statement"], residency_region="ap-south-1",
        ),
    )
    SERVICE.create_data_flow(
        session, "acme",
        SCHEMAS.DataFlowCreate(
            source_system="LOS", destination_system="Risky LSP", vendor_id=vendor_risk.vendor_id,
            data_elements=["aadhaar"], residency_region="us-east-1",
        ),
    )

    t1 = SERVICE.create_ticket(session, "acme", SCHEMAS.TicketCreate(title="Fix residency"))
    t2 = SERVICE.create_ticket(session, "acme", SCHEMAS.TicketCreate(title="Archive logs"))
    SERVICE.update_ticket_status(session, "acme", t2.ticket_id, SCHEMAS.TicketStatus.DONE)

    # Cross-tenant ticket update rejected
    with pytest.raises(SERVICE.GraphNotFoundError):
        SERVICE.update_ticket_status(session, "other", t1.ticket_id, SCHEMAS.TicketStatus.DONE)

    apr = SERVICE.append_approval(
        session, "acme",
        SCHEMAS.ApprovalCreate(
            subject_type="policy", subject_id=pol.policy_id,
            reviewer_name="Jane Doe", reviewer_role="GENERAL_COUNSEL",
            decision=SCHEMAS.ApprovalDecision.APPROVED, comments="Aligned with RBI 2025",
        ),
    )
    assert len(apr.signature_hash) == 64

    snap = SERVICE.get_fabric_snapshot(session, "acme")
    assert snap.policies_count == 1
    assert snap.journeys_count == 1
    assert snap.vendors_count == 2
    assert snap.at_risk_vendors_count == 1
    assert snap.consent_logs_count == 1
    assert snap.data_flows_count == 2
    assert snap.non_india_data_flows_count == 1
    assert snap.open_tickets_count == 1
    assert snap.approvals_count == 1

    # Other tenant sees an empty fabric snapshot
    snap_other = SERVICE.get_fabric_snapshot(session, "other")
    assert snap_other.vendors_count == 0
    assert snap_other.policies_count == 0


# ==============================================================================
# FastAPI Router Tests (auth, 401, 404, 422, happy path)
# ==============================================================================


def test_router_endpoints_and_status_codes(client):
    # Missing tenant context -> 401
    assert client.get("/v1/fabric/snapshot").status_code == 401

    headers = {"X-Test-Tenant": "acme", "X-Test-Scopes": "graph:write"}
    # Regression: canonical writes require ingestion:write (403 for ordinary graph:write callers)
    denied = client.post(
        "/v1/graph/nodes?canonical=true",
        headers=headers,
        json={"node_type": "OBLIGATION", "title": "Poison attempt", "external_ref": "rbi:evil#c1"},
    )
    assert denied.status_code == 403

    admin_headers = {"X-Test-Tenant": "acme", "X-Test-Scopes": "graph:write,ingestion:write"}
    r = client.post(
        "/v1/graph/nodes?canonical=true",
        headers=admin_headers,
        json={"node_type": "OBLIGATION", "title": "Consent audit trail", "external_ref": "rbi:123#c1"},
    )
    assert r.status_code == 201
    obl_id = r.json()["id"]

    # Missing obligation -> 404
    assert client.get("/v1/graph/obligations/OBL-DOESNOTEXIST/chain", headers=headers).status_code == 404

    # Incomplete chain reported cleanly
    chain_resp = client.get(f"/v1/graph/obligations/{obl_id}/chain", headers=headers)
    assert chain_resp.status_code == 200
    assert chain_resp.json()["chain_complete"] is False
    assert "CONTROL" in chain_resp.json()["missing_links"]

    # Self-loop -> 422
    loop_resp = client.post(
        "/v1/graph/edges",
        headers=headers,
        json={"from_node_id": obl_id, "to_node_id": obl_id, "edge_type": "DEPENDS_ON"},
    )
    assert loop_resp.status_code == 422

    # Snapshot works
    snap = client.get("/v1/fabric/snapshot", headers=headers)
    assert snap.status_code == 200
    assert snap.json()["obligations_count"] == 1
    assert snap.json()["incomplete_chains_count"] == 1
