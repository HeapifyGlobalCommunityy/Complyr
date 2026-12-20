"""Atlas acceptance/security tests with synthetic input and real database adapters."""
from datetime import datetime, timedelta, timezone
import io
import json
import os
import shutil
import subprocess
import zipfile

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import JSON, create_engine, func, select, update
from sqlalchemy.orm import sessionmaker

from app.atlas.models import AtlasImport, AtlasMapping
from app.atlas.parsers import MAX_BYTES, parse_document
from app.atlas.router import router
from app.atlas.service import AtlasService
from app.obligation_graph.models import FabricApproval, GraphEdge, GraphNode
from app.prag.redactor import PIIRedactor
from app.models import AuditEvidenceEntry, AuditEvidencePack
from sqlalchemy.dialects.postgresql import JSONB
from regulatory.orm_models import RegAuditEventRecord

TABLES = [GraphNode.__table__, GraphEdge.__table__, FabricApproval.__table__,
          RegAuditEventRecord.__table__, AtlasImport.__table__, AtlasMapping.__table__,
          AuditEvidenceEntry.__table__, AuditEvidencePack.__table__]
CSV = b"control,owner,risk,system,evidence\nReview LSP contracts,Compliance,HIGH,LOS,\nRetention check,,LOW,LMS,\n"


@pytest.fixture(params=["sqlite", "postgres"])
def store(request, tmp_path, monkeypatch):
    url = os.getenv("COMPLYR_TEST_DATABASE_URL") if request.param == "postgres" else f"sqlite:///{tmp_path / 'atlas.db'}"
    if not url:
        pytest.skip("COMPLYR_TEST_DATABASE_URL not set")
    engine = create_engine(url)
    if engine.dialect.name == "postgresql" and not (engine.url.database or "").startswith("complyr_test"):
        pytest.fail("Requires disposable complyr_test* database")
    if engine.dialect.name == "sqlite":
        for table in (AuditEvidenceEntry.__table__, AuditEvidencePack.__table__):
            for column in table.columns:
                if isinstance(column.type, JSONB):
                    monkeypatch.setattr(column, "type", JSON())
    for table in TABLES:
        table.create(engine, checkfirst=True)
    sf = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    yield sf
    for table in reversed(TABLES):
        table.drop(engine)
    engine.dispose()


def service(sf):
    return AtlasService(sf, notifier=lambda: None)


def prepared(sf, content=CSV, filename="messy.csv"):
    svc = service(sf)
    result = svc.submit("tenant-a", filename, "risk_register", content)
    assert svc.process_one()
    return svc, result["import_id"]


def decide(mapping_id, decision="APPROVED", **corrections):
    return {"mapping_id": mapping_id, "decision": decision, "corrections": corrections}


def review(svc, import_id, decisions, **kwargs):
    return svc.review("tenant-a", import_id, decisions, actor_id="key-a", reviewer_name="Compliance reviewer",
                      comments="Inspected source", confirmed=True, **kwargs)


def test_messy_register_is_draft_only_and_confidence_is_visible(store):
    svc, import_id = prepared(store)
    mappings = svc.mappings("tenant-a", import_id)
    assert len(mappings) == 2
    assert all(m["status"] == "PENDING_REVIEW" for m in mappings)
    assert any(m["proposal"]["low_confidence"] for m in mappings)
    assert any(m["proposal"]["high_risk"] for m in mappings)
    assert svc.get_import("tenant-a", import_id)["diagnostics"]["auto_approved"] == 0
    with store() as session:
        assert session.scalar(select(func.count()).select_from(GraphNode)) == 0


def test_approved_mapping_populates_existing_graph_with_provenance_and_audit(store):
    svc, import_id = prepared(store)
    mappings = svc.mappings("tenant-a", import_id)
    decisions = [decide(m["mapping_id"], title=m["proposal"]["fields"]["title"]) for m in mappings]
    result = review(svc, import_id, decisions)
    assert all(d["status"] == "APPROVED" for d in result)
    assert review(svc, import_id, decisions) == result  # Exact replay: no duplicated nodes/approvals.
    with store() as session:
        nodes = session.scalars(select(GraphNode)).all()
        assert {n.node_type for n in nodes} >= {"CONTROL", "OWNER", "SYSTEM", "RISK"}
        assert all(n.tenant_id == "tenant-a" for n in nodes)
        assert all(n.attributes["not_verified_regulatory_truth"] for n in nodes)
        assert all(n.attributes["source_artifact_sha256"] for n in nodes)
        assert session.scalar(select(func.count()).select_from(FabricApproval)) == 2
        assert session.scalar(select(func.count()).select_from(RegAuditEventRecord)) == 2
        assert session.scalar(select(func.count()).select_from(GraphEdge)) > 0


def test_batch_review_rolls_back_graph_approvals_and_mapping_changes(store):
    svc, import_id = prepared(store)
    mappings = svc.mappings("tenant-a", import_id)
    with pytest.raises(ValueError):
        review(svc, import_id, [decide(mappings[0]["mapping_id"]), decide(mappings[1]["mapping_id"], title="")])
    assert all(m["status"] == "PENDING_REVIEW" for m in svc.mappings("tenant-a", import_id))
    with store() as session:
        for model in (GraphNode, GraphEdge, FabricApproval, RegAuditEventRecord):
            assert session.scalar(select(func.count()).select_from(model)) == 0


def test_rejection_and_review_conflicts_do_not_publish(store):
    svc, import_id = prepared(store)
    mapping_id = svc.mappings("tenant-a", import_id)[0]["mapping_id"]
    review(svc, import_id, [decide(mapping_id, "REJECTED")])
    with pytest.raises(ValueError, match="already reviewed"):
        review(svc, import_id, [decide(mapping_id)])
    with store() as session:
        assert session.scalar(select(func.count()).select_from(GraphNode)) == 0


def test_import_is_idempotent_tenant_scoped_and_recovers_lost_notification(store):
    def failed_notify():
        raise ConnectionError("broker down")

    svc = AtlasService(store, failed_notify)
    first = svc.submit("tenant-a", "register.csv", "risk_register", CSV)
    assert svc.submit("tenant-a", "register.csv", "risk_register", CSV)["import_id"] == first["import_id"]
    restarted = service(store)
    assert restarted.process_one()
    assert not restarted.process_one()
    with pytest.raises(KeyError):
        restarted.get_import("tenant-b", first["import_id"])
    with pytest.raises(KeyError):
        restarted.mappings("tenant-b", first["import_id"])
    assert restarted.imports("tenant-b") == []


def test_expired_worker_claim_recovers_without_duplicate_proposals(store):
    svc = service(store)
    row = svc.submit("tenant-a", "register.csv", "risk_register", CSV)
    with store() as session:
        session.execute(update(AtlasImport).where(AtlasImport.import_id == row["import_id"]).values(
            status="PROCESSING", lease_token="lost", lease_until=datetime.now(timezone.utc) - timedelta(seconds=2)))
        session.commit()
    assert service(store).process_one()
    assert len(svc.mappings("tenant-a", row["import_id"])) == 2


def test_pii_is_redacted_from_proposals_reviews_and_graph(store):
    svc, import_id = prepared(store, b"control,owner,risk\nCheck PAN ABCDE1234F,person@example.org,HIGH\n")
    mappings = svc.mappings("tenant-a", import_id)
    encoded = json.dumps(mappings)
    assert "ABCDE1234F" not in encoded and "person@example.org" not in encoded
    review(svc, import_id, [decide(mappings[0]["mapping_id"], title="Review ABCDE1234F")])
    with store() as session:
        encoded = json.dumps([n.attributes for n in session.scalars(select(GraphNode))])
        assert "ABCDE1234F" not in encoded


def test_real_xlsx_parser_handles_preamble_and_keeps_formulas_explicit(store):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Sample risk register"])
    sheet.append(["Control", "Owner", "Risk rating"])
    sheet.append(["=1+1", "Compliance", "HIGH"])
    stream = io.BytesIO()
    workbook.save(stream)
    svc, import_id = prepared(store, stream.getvalue(), "register.xlsx")
    mapping = svc.mappings("tenant-a", import_id)[0]
    assert mapping["confidence"] == 0.25
    assert mapping["proposal"]["fields"]["title"] == "=1+1"
    assert mapping["proposal"]["source"]["row"] == 3


def test_pdf_layout_blocks_and_sop_text_are_real_extraction(store):
    import fitz

    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 72), "The compliance team shall review vendor due diligence every year.")
        content = pdf.tobytes()
    svc, import_id = prepared(store, content, "contract.pdf")
    proposal = svc.mappings("tenant-a", import_id)[0]["proposal"]
    assert proposal["source"]["page"] == 1
    assert len(proposal["source"]["bbox"]) == 4
    assert proposal["method"] == "pdf_layout_block"
    assert proposal["low_confidence"] and proposal["requires_human_review"]
    records = parse_document("policy.txt", b"Retention policy\n\nReview records annually.", PIIRedactor("test"))
    assert len(records) == 2


def test_malformed_documents_fail_visibly_without_partial_candidates(store):
    for filename, content in (("bad.xlsx", b"not zip"), ("bad.pdf", b"not pdf"),
                              ("register.csv", b"control,owner\nC,O\n" + b"x" * 5000 + b",O\n")):
        svc, import_id = prepared(store, content, filename)
        result = svc.get_import("tenant-a", import_id)
        assert result["status"] == "FAILED" and result["error"]
        assert svc.mappings("tenant-a", import_id) == []


def test_real_api_permissions_limits_review_and_tenant_boundary(store):
    app = FastAPI()
    app.state.atlas_service = service(store)
    app.include_router(router)

    @app.middleware("http")
    async def identity(request: Request, call_next):
        # Explicit test identity injection, never used by the real app.
        if request.headers.get("Authorization"):
            request.state.tenant_id = request.headers.get("X-Test-Tenant", "tenant-a")
            request.state.api_key_id = "key-a"
            request.state.scopes = request.headers.get("X-Test-Scopes", "graph:read graph:write").split()
        return await call_next(request)

    client = TestClient(app)
    headers = {"Authorization": "Bearer test"}
    assert client.get("/v1/atlas/imports").status_code == 401
    assert client.post("/v1/atlas/imports?filename=r.csv&source_kind=risk_register", content=CSV,
                       headers={**headers, "X-Test-Scopes": "graph:read"}).status_code == 403
    response = client.post("/v1/atlas/imports?filename=r.csv&source_kind=risk_register", content=CSV, headers=headers)
    assert response.status_code == 202
    import_id = response.json()["import_id"]
    assert client.get(f"/v1/atlas/imports/{import_id}", headers={**headers, "X-Test-Tenant": "tenant-b"}).status_code == 404
    app.state.atlas_service.process_one()
    rows = client.get(f"/v1/atlas/imports/{import_id}/mappings", headers=headers).json()["mappings"]
    body = {"reviewer_name": "Reviewer", "decisions": [decide(rows[0]["mapping_id"])]}
    assert client.post(f"/v1/atlas/imports/{import_id}/review", json=body, headers=headers).status_code == 422
    body["confirm_human_review"] = True
    assert client.post(f"/v1/atlas/imports/{import_id}/review", json=body, headers=headers).status_code == 200
    assert client.post("/v1/atlas/imports?filename=bad.exe&source_kind=sop", content=b"x", headers=headers).status_code == 422
    assert client.post("/v1/atlas/imports?filename=x.txt&source_kind=sop", content=b"x" * (MAX_BYTES + 1), headers=headers).status_code == 413


def test_workbook_zip_bombs_hidden_sheets_and_unsupported_inputs_are_rejected():
    from openpyxl import Workbook

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b"x" * (31 * 1024 * 1024))
    with pytest.raises(ValueError, match="expanded"):
        parse_document("bomb.xlsx", buffer.getvalue(), PIIRedactor("test"))
    for filename in ("../input.csv", "input.xlsm", "input.exe"):
        with pytest.raises(ValueError):
            parse_document(filename, b"test", PIIRedactor("test"))
    workbook = Workbook()
    workbook.active.append(["Control", "Owner"])
    workbook.active.append(["Review", "Compliance"])
    workbook.create_sheet("Hidden").sheet_state = "hidden"
    stream = io.BytesIO()
    workbook.save(stream)
    with pytest.raises(ValueError, match="Hidden"):
        parse_document("hidden.xlsx", stream.getvalue(), PIIRedactor("test"))
    with pytest.raises(ValueError, match="unnamed"):
        parse_document("unnamed.csv", b"control,\nReview,0\n", PIIRedactor("test"))


def test_atlas_scopes_worker_schedule_and_console_javascript():
    from app.authorization import required_scope_for_request
    from app.celery_app import celery_app
    from app.console.router import _CONSOLE_HTML

    assert required_scope_for_request("/v1/atlas/imports", "POST") == "graph:write"
    assert required_scope_for_request("/v1/atlas/imports/x/mappings", "GET") == "graph:read"
    assert celery_app.conf.beat_schedule["recover-atlas-intake"]["schedule"] == 30.0
    script = _CONSOLE_HTML.split("<script>")[1].split("</script>")[0]
    if shutil.which("node"):
        subprocess.run(["node", "--check"], input=script, text=True, check=True, capture_output=True)
    assert "confirm_human_review: true" in script and "window.confirm" in script


def test_context_entities_are_preserved_without_certifying_evidence(store):
    svc, import_id = prepared(store, b"control,owner,risk,product,journey,vendor,policy,data elements,exceptions,evidence\n"
        b"Review,Compliance,HIGH,Loan,Onboarding,LSP A,Policy A,PAN,None,evidence.pdf\n")
    mapping_id = svc.mappings("tenant-a", import_id)[0]["mapping_id"]
    review(svc, import_id, [decide(mapping_id)])
    with store() as session:
        facets = session.scalars(select(GraphNode).where(GraphNode.node_type == "APPLIES_TO")).all()
        assert {n.attributes["facet_type"] for n in facets} == {"product", "journey", "vendor", "policy", "data_elements", "exceptions"}
        assert all(n.attributes["not_an_applicability_assessment"] for n in facets)
        control = session.scalar(select(GraphNode).where(GraphNode.node_type == "CONTROL"))
        assert control.attributes["evidence_gap"] is True
        assert control.attributes["evidence_verification_status"] == "UNVERIFIED"


def test_failed_import_retry_is_explicit_and_scoped(store, monkeypatch):
    import app.atlas.service as module
    original = module.parse_document
    monkeypatch.setattr(module, "parse_document", lambda *a: (_ for _ in ()).throw(RuntimeError("OCR unavailable")))
    svc, import_id = prepared(store)
    assert svc.get_import("tenant-a", import_id)["status"] == "FAILED"
    with pytest.raises(KeyError):
        svc.retry_import("tenant-b", import_id)
    monkeypatch.setattr(module, "parse_document", original)
    assert svc.retry_import("tenant-a", import_id)["status"] == "QUEUED"
    assert svc.process_one()
    assert len(svc.mappings("tenant-a", import_id)) == 2
    with pytest.raises(ValueError):
        svc.retry_import("tenant-a", import_id)


def test_real_bearer_auth_cannot_be_bypassed_by_tenant_headers(store, monkeypatch):
    from app.auth import create_tenant_key
    from app import auth_middleware
    from app.models import APIKey, TenantOrganization

    engine = store.kw["bind"]
    if engine.dialect.name == "sqlite":
        # The production API-key schema is PostgreSQL JSONB. Keep this unit-test
        # adapter explicit instead of relying on another test module's compiler hook.
        monkeypatch.setattr(APIKey.__table__.c.scopes, "type", JSON())
    auth_tables = [TenantOrganization.__table__, APIKey.__table__]
    for table in auth_tables:
        table.create(engine, checkfirst=True)
    try:
        with store() as session:
            write_key = create_tenant_key(session, tenant_id="tenant-a", tenant_name="A", key_name="writer",
                                         scopes=["graph:read", "graph:write"])
            other_key = create_tenant_key(session, tenant_id="tenant-b", tenant_name="B", key_name="reader",
                                         scopes=["graph:read"])
        monkeypatch.setattr(auth_middleware, "SessionLocal", store)
        app = FastAPI()
        app.state.atlas_service = service(store)
        app.include_router(router)
        app.middleware("http")(auth_middleware.authenticate_scoped_request)
        client = TestClient(app)
        path = "/v1/atlas/imports?filename=auth.csv&source_kind=risk_register"
        assert client.post(path, content=CSV).status_code == 401
        assert client.post(path, content=CSV, headers={"Authorization": "Bearer " + other_key}).status_code == 403
        result = client.post(path, content=CSV, headers={"Authorization": "Bearer " + write_key, "X-Tenant-ID": "tenant-b"})
        assert result.status_code == 202
        import_id = result.json()["import_id"]
        assert client.get(f"/v1/atlas/imports/{import_id}", headers={"Authorization": "Bearer " + other_key,
            "X-Tenant-ID": "tenant-a"}).status_code == 404
    finally:
        for table in reversed(auth_tables):
            table.drop(engine)


def test_review_progress_and_numeric_pagination_are_stable(store):
    content = b"control,owner,risk\n" + b"".join(f"Control {i},Owner,LOW\n".encode() for i in range(13))
    svc, import_id = prepared(store, content)
    rows = svc.mappings("tenant-a", import_id, limit=3, offset=9)
    assert [r["proposal"]["fields"]["title"] for r in rows] == ["Control 9", "Control 10", "Control 11"]
    before = svc.get_import("tenant-a", import_id)["review_progress"]
    assert before == {"total": 13, "pending": 13, "approved": 0, "rejected": 0, "complete": False}
    review(svc, import_id, [decide(rows[0]["mapping_id"]), decide(rows[1]["mapping_id"], "REJECTED")])
    progress = svc.imports("tenant-a")[0]["review_progress"]
    assert progress["pending"] == 11 and progress["approved"] == progress["rejected"] == 1


def test_approved_graph_view_and_vault_pack_are_import_and_tenant_scoped(store):
    svc, import_id = prepared(store)
    assert svc.approved_graph("tenant-a", import_id)["nodes"] == []
    with pytest.raises(ValueError, match="Finish reviewing"):
        svc.evidence_pack("tenant-a", import_id)
    rows = svc.mappings("tenant-a", import_id)
    review(svc, import_id, [decide(rows[0]["mapping_id"], owner="Corrected owner"),
                            decide(rows[1]["mapping_id"], "REJECTED")])
    assert svc.get_import("tenant-a", import_id)["review_progress"]["complete"]
    graph = svc.approved_graph("tenant-a", import_id)
    assert {n["node_type"] for n in graph["nodes"]} >= {"CONTROL", "OWNER", "SYSTEM", "RISK"}
    assert any(n["title"] == "Corrected owner" for n in graph["nodes"])
    page = svc.approved_graph("tenant-a", import_id, limit=1)
    assert len(page["nodes"]) == 1 and page["total_nodes"] == graph["total_nodes"]
    pack = svc.evidence_pack("tenant-a", import_id)
    assert pack["event_count"] == 5  # received, processing, parsed, two review decisions
    assert pack["manifest"]["source_bytes_included"] is False
    assert svc.verify_evidence_pack("tenant-a", import_id, pack["pack_id"])["valid"]
    for operation in (svc.approved_graph, svc.evidence_pack):
        with pytest.raises(KeyError):
            operation("tenant-b", import_id)
    with pytest.raises(KeyError):
        svc.verify_evidence_pack("tenant-b", import_id, pack["pack_id"])
    second = svc.submit("tenant-a", "other.csv", "risk_register", CSV)["import_id"]
    with pytest.raises(KeyError):
        svc.verify_evidence_pack("tenant-a", second, pack["pack_id"])


def test_vault_failure_rolls_back_graph_review_and_approvals(store, monkeypatch):
    svc, import_id = prepared(store)
    mapping_id = svc.mappings("tenant-a", import_id)[0]["mapping_id"]

    def unavailable(*args, **kwargs):
        raise RuntimeError("vault unavailable")

    monkeypatch.setattr(svc.vault, "record_event_in_session", unavailable)
    with pytest.raises(RuntimeError):
        review(svc, import_id, [decide(mapping_id)])
    assert svc.mappings("tenant-a", import_id)[0]["status"] == "PENDING_REVIEW"
    with store() as session:
        for model in (GraphNode, GraphEdge, FabricApproval, RegAuditEventRecord):
            assert session.scalar(select(func.count()).select_from(model)) == 0
        assert session.scalar(select(func.count()).select_from(AuditEvidenceEntry)) == 3


def test_altered_proposal_or_confidence_is_not_approved(store):
    svc, import_id = prepared(store)
    row = svc.mappings("tenant-a", import_id)[0]
    with store() as session:
        mapping = session.get(AtlasMapping, row["mapping_id"])
        mapping.payload_json = {**mapping.payload_json, "fields": {"title": "Altered after parsing"}}
        session.commit()
    with pytest.raises(ValueError, match="integrity"):
        review(svc, import_id, [decide(row["mapping_id"])])
    with store() as session:
        assert session.scalar(select(func.count()).select_from(GraphNode)) == 0


def test_unified_api_lifespan_initializes_verifier_and_atlas(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import app.main as main

    closed = []
    monkeypatch.setattr(main, "init_db", lambda: None)  # Pure lifecycle unit test; real migrations are tested separately.
    monkeypatch.setattr(main, "OrchestrationService", lambda: SimpleNamespace(close=lambda: closed.append(True)))
    app = FastAPI()

    async def startup():
        async with main.lifespan(app):
            assert isinstance(app.state.atlas_service, AtlasService)
            assert isinstance(app.state.verifier.graph, main.PostgresTenantGraphRepo)

    asyncio.run(startup())
    assert closed == [True]


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Actual OCR requires local Tesseract; covered in Docker")
def test_actual_screenshot_ocr_without_vision_or_model_substitution():
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1000, 180), "white")
    font = ImageFont.load_default(size=32)
    ImageDraw.Draw(image).text((20, 40), "Control: Review vendor contracts annually", fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    records = parse_document("screen.png", buffer.getvalue(), PIIRedactor("test"))
    assert records and records[0]["method"] == "tesseract_ocr_not_vision"
    assert "vendor" in records[0]["source"]["quote"].lower()
