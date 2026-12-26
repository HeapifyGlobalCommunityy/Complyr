"""Atlas intake jobs and transactional batch review into the existing graph."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import secrets
import uuid

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.audit_vault import AuditVaultService
from app.obligation_graph.models import FabricApproval, GraphEdge, GraphNode
from app.obligation_graph.schemas import EdgeCreate, EdgeResponse, NodeCreate, NodeResponse, NodeType
from app.obligation_graph.service import create_or_update_node, link_nodes
from app.prag.ner import build_default_ner_backend
from app.prag.redactor import PIIRedactor
from regulatory.orm_models import RegAuditEventRecord
from .models import AtlasImport, AtlasMapping
from .parsers import MAX_TEXT, PARSER_VERSION, parse_document, validate_upload

logger = logging.getLogger(__name__)
_redactor = PIIRedactor.from_env(ner_backend=build_default_ner_backend())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


class AtlasService:
    def __init__(self, session_factory=None, notifier=None):
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        self.sf, self.notifier = session_factory, notifier
        self.vault = AuditVaultService(session_factory)

    def _open_tenant_session(self, tenant_id: str):
        from app.db import tenant_session

        return tenant_session(tenant_id, session_factory=self.sf)

    def submit(self, tenant_id, filename, source_kind, content):
        validate_upload(filename, content)
        content_hash = hashlib.sha256(content).hexdigest()
        key = digest([content_hash, filename, source_kind, PARSER_VERSION])
        with self._open_tenant_session(tenant_id) as session:
            existing = session.scalar(select(AtlasImport).where(AtlasImport.tenant_id == tenant_id,
                                                               AtlasImport.import_key == key))
            if existing:
                return self._import(existing)
            row = AtlasImport(import_id=f"atl_{uuid.uuid4().hex}", tenant_id=tenant_id,
                              import_key=key, filename=filename, source_kind=source_kind,
                              content_sha256=content_hash, content_bytes=content, status="QUEUED",
                              parser_version=PARSER_VERSION)
            session.add(row)
            try:
                self.vault.record_event_in_session(session, tenant_id=tenant_id, workflow_id=row.import_id,
                    event_type="atlas.import.received", subject_type="ATLAS_IMPORT", subject_id=row.import_id,
                    artifact_ref=f"atlas://imports/{row.import_id}", artifact_sha256=content_hash,
                    payload={"filename": _redactor.redact(filename).redacted_text, "source_kind": source_kind,
                             "parser_version": PARSER_VERSION, "source_sha256": content_hash})
                session.commit()
            except IntegrityError:
                session.rollback()
                row = session.scalar(select(AtlasImport).where(AtlasImport.tenant_id == tenant_id,
                                                              AtlasImport.import_key == key))
                if row is None:
                    raise
                return self._import(row)
            result = self._import(row)
        try:
            if self.notifier is not None:
                self.notifier()
            else:
                from app.celery_app import celery_app
                celery_app.send_task("app.tasks.run_atlas_intake_task", retry=False)
        except Exception:
            logger.warning("Atlas import saved; periodic worker will recover notification failure")
        return result

    @staticmethod
    def _import(row, counts=None):
        counts = counts or {}
        progress = {"total": sum(counts.values()), "pending": counts.get("PENDING_REVIEW", 0),
                    "approved": counts.get("APPROVED", 0), "rejected": counts.get("REJECTED", 0)}
        progress["complete"] = bool(progress["total"] and progress["pending"] == 0)
        return {"import_id": row.import_id, "filename": _redactor.redact(row.filename).redacted_text,
                "source_kind": row.source_kind, "status": row.status, "content_sha256": row.content_sha256,
                "parser_version": row.parser_version, "diagnostics": row.diagnostics,
                "error": row.error, "created_at": row.created_at.isoformat(), "review_progress": progress}

    @staticmethod
    def _review_counts(session, tenant_id, import_ids):
        result = {}
        for import_id, status, count in session.execute(select(
            AtlasMapping.import_id, AtlasMapping.status, func.count(),
        ).where(AtlasMapping.tenant_id == tenant_id, AtlasMapping.import_id.in_(import_ids))
            .group_by(AtlasMapping.import_id, AtlasMapping.status)):
            result.setdefault(import_id, {})[status] = count
        return result

    def imports(self, tenant_id, limit=50):
        with self._open_tenant_session(tenant_id) as session:
            rows = session.scalars(select(AtlasImport).where(AtlasImport.tenant_id == tenant_id)
                .order_by(AtlasImport.created_at.desc()).limit(limit)).all()
            counts = self._review_counts(session, tenant_id, [row.import_id for row in rows])
            return [self._import(row, counts.get(row.import_id)) for row in rows]

    def get_import(self, tenant_id, import_id):
        with self._open_tenant_session(tenant_id) as session:
            row = session.get(AtlasImport, import_id)
            if row is None or row.tenant_id != tenant_id:
                raise KeyError("Atlas import not found")
            counts = self._review_counts(session, tenant_id, [import_id])
            return self._import(row, counts.get(import_id))

    def retry_import(self, tenant_id, import_id, *, actor_id=None):
        with self._open_tenant_session(tenant_id) as session:
            row = session.scalar(select(AtlasImport).where(AtlasImport.import_id == import_id,
                AtlasImport.tenant_id == tenant_id).with_for_update())
            if row is None:
                raise KeyError("Atlas import not found")
            if row.status != "FAILED":
                raise ValueError("Only failed imports may be retried")
            row.status, row.error = "QUEUED", None
            self.vault.record_event_in_session(session, tenant_id=tenant_id, workflow_id=import_id,
                event_type="atlas.import.retry_requested", actor_id=actor_id,
                payload={"previous_attempts": row.attempts}, subject_type="ATLAS_IMPORT", subject_id=import_id)
            session.commit()
            return self._import(row)  # Beat wakes this durable request within 30 seconds.

    def process_one(self):
        with self.sf() as session:
            row = session.scalar(select(AtlasImport).where(or_(
                AtlasImport.status == "QUEUED",
                and_(AtlasImport.status == "PROCESSING", AtlasImport.lease_until <= func.now()),
            )).order_by(AtlasImport.created_at).with_for_update(skip_locked=True).limit(1))
            if row is None:
                return False
            now = session.scalar(select(func.now()))
            token = uuid.uuid4().hex
            row.status, row.lease_token, row.lease_until = "PROCESSING", token, now + timedelta(minutes=15)
            row.attempts += 1
            import_id, filename, content, tenant_id = row.import_id, row.filename, bytes(row.content_bytes), row.tenant_id
            expected_hash = row.content_sha256
            self.vault.record_event_in_session(session, tenant_id=tenant_id, workflow_id=import_id,
                event_type="atlas.import.processing_started", payload={"attempt": row.attempts},
                subject_type="ATLAS_IMPORT", subject_id=import_id)
            session.commit()
        try:
            if hashlib.sha256(content).hexdigest() != expected_hash:
                raise ValueError("Source integrity check failed")
            records = parse_document(filename, content, _redactor)
            if not records or sum(len(json.dumps(r)) for r in records) > MAX_TEXT:
                raise ValueError("No extractable content or candidate output exceeds safe text limit")
            with self._open_tenant_session(tenant_id) as session:
                row = session.scalar(select(AtlasImport).where(AtlasImport.import_id == import_id).with_for_update())
                if row.lease_token != token:
                    return True
                for index, record in enumerate(records):
                    fields = record["fields"]
                    risk = str(fields.get("risk", "")).upper()
                    record.update({"high_risk": risk not in {"LOW", "MEDIUM"},
                                   "risk_unclassified": risk not in {"LOW", "MEDIUM", "HIGH", "CRITICAL", "H", "VERY HIGH"},
                                   "low_confidence": record["confidence"] < 0.85,
                                   "source_artifact_sha256": expected_hash,
                                   "signal_type": "TENANT_FACT_DRAFT", "requires_human_review": True})
                    record["mapping_sha256"] = digest(record)
                    session.add(AtlasMapping(mapping_id=f"map_{import_id[4:]}_{index}", import_id=import_id,
                                             tenant_id=tenant_id, status="PENDING_REVIEW",
                                             confidence=record["confidence"], payload_json=record))
                row.status, row.lease_token, row.lease_until = "READY_FOR_REVIEW", None, None
                row.diagnostics = {"candidate_count": len(records), "auto_approved": 0,
                                   "methods": sorted({r["method"] for r in records}),
                                   "limitations": ["Heuristic scores are not calibrated probabilities",
                                                    "No semantic vision/model interpretation or external connector used"]}
                self.vault.record_event_in_session(session, tenant_id=tenant_id, workflow_id=import_id,
                    event_type="atlas.import.parsed", payload=row.diagnostics,
                    subject_type="ATLAS_IMPORT", subject_id=import_id,
                    artifact_ref=f"atlas://imports/{import_id}", artifact_sha256=expected_hash)
                session.commit()
        except Exception as exc:
            logger.warning("Atlas parse failed import=%s type=%s", import_id, type(exc).__name__)
            with self._open_tenant_session(tenant_id) as session:
                row = session.scalar(select(AtlasImport).where(AtlasImport.import_id == import_id).with_for_update())
                if row.lease_token == token:
                    row.status, row.lease_token, row.lease_until = "FAILED", None, None
                    row.error = "Parsing failed: check file format, intake limits and local OCR availability"
                    self.vault.record_event_in_session(session, tenant_id=tenant_id, workflow_id=import_id,
                        event_type="atlas.import.failed", payload={"error_type": type(exc).__name__},
                        subject_type="ATLAS_IMPORT", subject_id=import_id)
                    session.commit()
        return True

    def mappings(self, tenant_id, import_id, *, limit=100, offset=0):
        self.get_import(tenant_id, import_id)
        with self._open_tenant_session(tenant_id) as session:
            rows = session.scalars(select(AtlasMapping).where(AtlasMapping.tenant_id == tenant_id,
                AtlasMapping.import_id == import_id).order_by(func.length(AtlasMapping.mapping_id),
                AtlasMapping.mapping_id).limit(limit).offset(offset)).all()
            return [{"mapping_id": row.mapping_id, "status": row.status, "confidence": row.confidence,
                     "proposal": row.payload_json, "review": row.review_json} for row in rows]

    def review(self, tenant_id, import_id, decisions, *, actor_id, reviewer_name, comments, confirmed=False):
        """Review all selected mappings atomically; no canonical or remediation writes."""
        self.get_import(tenant_id, import_id)
        ids = [decision["mapping_id"] for decision in decisions]
        if not confirmed or not reviewer_name.strip() or not actor_id or len(ids) != len(set(ids)) or not ids:
            raise ValueError("Authenticated actor and unique, nonempty mapping selection required")
        with self._open_tenant_session(tenant_id) as session:
            rows = session.scalars(select(AtlasMapping).where(AtlasMapping.tenant_id == tenant_id,
                AtlasMapping.import_id == import_id, AtlasMapping.mapping_id.in_(ids)).order_by(
                AtlasMapping.mapping_id).with_for_update()).all()
            if len(rows) != len(ids):
                raise KeyError("Atlas mapping not found")
            by_id = {decision["mapping_id"]: decision for decision in decisions}
            output = []
            for row in rows:
                decision = by_id[row.mapping_id]
                request_hash = digest([actor_id, reviewer_name, comments, decision])
                if row.status != "PENDING_REVIEW":
                    if (row.review_json or {}).get("request_sha256") != request_hash:
                        raise ValueError("Mapping already reviewed; create a new intake version for changes")
                    output.append({"mapping_id": row.mapping_id, "status": row.status})
                    continue
                original = {k: v for k, v in row.payload_json.items() if k != "mapping_sha256"}
                if digest(original) != row.payload_json.get("mapping_sha256") or row.confidence != original.get("confidence"):
                    raise ValueError("Mapping integrity check failed; do not approve altered proposals")
                fields = {**row.payload_json["fields"], **(decision.get("corrections") or {})}
                fields = {k: _redactor.redact(str(v)).redacted_text for k, v in fields.items()}
                if not fields.get("title", "").strip() or len(fields["title"]) > 500:
                    raise ValueError("A reviewed title must contain 1 to 500 characters")
                approved = decision["decision"] == "APPROVED"
                node_ids = self._publish(session, tenant_id, row, fields) if approved else []
                review = {"actor_api_key_id": actor_id, "reviewer_name": _redactor.redact(reviewer_name).redacted_text,
                          "reviewer_identity_source": "API_KEY_PLUS_SELF_DECLARED_HUMAN_NAME",
                          "decision": decision["decision"], "comments": _redactor.redact(comments).redacted_text,
                          "reviewed_fields": fields, "request_sha256": request_hash,
                          "original_mapping_sha256": row.payload_json["mapping_sha256"],
                          "node_ids": node_ids, "at": datetime.now(timezone.utc).isoformat()}
                review["review_sha256"] = digest(review)
                row.status, row.review_json = decision["decision"], review
                session.add(FabricApproval(approval_id=f"APR-{uuid.uuid4().hex}", tenant_id=tenant_id,
                    subject_type="ATLAS_MAPPING", subject_id=row.mapping_id,
                    reviewer_name=review["reviewer_name"], reviewer_role="ATLAS_REVIEWER_SELF_DECLARED",
                    decision=row.status, comments=review["comments"], signature_hash=review["review_sha256"]))
                session.add(RegAuditEventRecord(tenant_id=tenant_id, event_id=f"evt_{uuid.uuid4().hex}",
                    payload_json={"event_id": f"atlas-{row.mapping_id}", "tenant_id": tenant_id,
                                  "event_type": "atlas.mapping.reviewed", "resource_id": row.mapping_id,
                                  "created_at": review["at"], "payload": review}))
                self.vault.record_event_in_session(session, tenant_id=tenant_id, workflow_id=import_id,
                    event_type="atlas.mapping.reviewed", subject_type="ATLAS_MAPPING", subject_id=row.mapping_id,
                    actor_id=actor_id, actor_role="API_KEY_WITH_SELF_DECLARED_HUMAN_NAME", payload=review,
                    artifact_ref=f"atlas://imports/{import_id}",
                    artifact_sha256=row.payload_json["source_artifact_sha256"])
                output.append({"mapping_id": row.mapping_id, "status": row.status})
            session.commit()
            return output

    def approved_graph(self, tenant_id, import_id, *, limit=500, offset=0):
        self.get_import(tenant_id, import_id)
        with self._open_tenant_session(tenant_id) as session:
            scoped = (GraphNode.tenant_id == tenant_id,
                      GraphNode.attributes["atlas_import_id"].as_string() == import_id)
            total = session.scalar(select(func.count()).select_from(GraphNode).where(*scoped))
            nodes = session.scalars(select(GraphNode).where(*scoped).order_by(GraphNode.id)
                                    .limit(limit).offset(offset)).all()
            ids = [node.id for node in nodes]
            edges = session.scalars(select(GraphEdge).where(GraphEdge.tenant_id == tenant_id,
                GraphEdge.from_node_id.in_(ids), GraphEdge.to_node_id.in_(ids)).order_by(GraphEdge.id)).all()
            return {"nodes": [NodeResponse.model_validate(n).model_dump(mode="json") for n in nodes],
                    "edges": [EdgeResponse.model_validate(e).model_dump(mode="json") for e in edges],
                    "total_nodes": total, "limit": limit, "offset": offset,
                    "edges_within_page_only": True}

    def evidence_pack(self, tenant_id, import_id):
        source = self.get_import(tenant_id, import_id)
        if not source["review_progress"]["complete"]:
            raise ValueError("Finish reviewing all mappings before creating a validation evidence pack")
        reviews = self.mappings(tenant_id, import_id, limit=1000)
        manifest = {"tenant_id": tenant_id, "workflow_id": import_id,
                    "source": source, "mappings": reviews,
                    "artifact_refs": [f"atlas://imports/{import_id}"],
                    "scope": "Intake validation only; not regulatory verification or remediation closure",
                    "source_bytes_included": False}
        return self.vault.create_evidence_pack(tenant_id=tenant_id, workflow_id=import_id, manifest=manifest)

    def verify_evidence_pack(self, tenant_id, import_id, pack_id):
        self.get_import(tenant_id, import_id)
        pack = self.vault.get_evidence_pack(pack_id, tenant_id=tenant_id)
        if pack is None or pack["workflow_id"] != import_id:
            raise KeyError("Atlas evidence pack not found")
        return self.vault.verify_pack(pack_id, tenant_id=tenant_id)

    @staticmethod
    def _publish(session, tenant_id, mapping, fields):
        provenance = {"atlas_mapping_id": mapping.mapping_id, "atlas_import_id": mapping.import_id,
                      "source": mapping.payload_json["source"], "source_artifact_sha256": mapping.payload_json["source_artifact_sha256"],
                      "signal_type": "HUMAN_VALIDATED_TENANT_FACT", "fields": fields,
                      "not_verified_regulatory_truth": True, "evidence_gap": True,
                      "evidence_reference_claimed": fields.get("evidence"),
                      "evidence_verification_status": "UNVERIFIED"}
        control = create_or_update_node(session, tenant_id, NodeCreate(
            node_type=NodeType.CONTROL, title=fields["title"], description=fields.get("description", ""),
            external_ref=f"atlas:{mapping.mapping_id}", confidence=mapping.confidence,
            requires_human_review=False, attributes=provenance), commit=False)
        nodes = [control.id]
        for field, kind, relation in (("owner", "OWNER", "OWNED_BY"), ("system", "SYSTEM", "IMPLEMENTED_IN"),
                                      ("risk", "RISK", "CARRIES_RISK")):
            if not fields.get(field):
                continue
            node = create_or_update_node(session, tenant_id, NodeCreate(
                node_type=kind, title=fields[field][:500], external_ref=f"atlas:{mapping.mapping_id}:{field}",
                confidence=mapping.confidence, attributes=provenance), commit=False)
            link_nodes(session, tenant_id, EdgeCreate(from_node_id=control.id, to_node_id=node.id,
                edge_type=relation, confidence=mapping.confidence, rationale="Human-validated Atlas mapping",
                metadata_json={"atlas_mapping_id": mapping.mapping_id}), commit=False)
            nodes.append(node.id)
        # The existing graph has no separate PRODUCT/JOURNEY/VENDOR node types.
        # Preserve them as typed tenant context, not newly invented legal obligations.
        for field in ("product", "journey", "vendor", "policy", "data_elements", "exceptions"):
            if not fields.get(field):
                continue
            node = create_or_update_node(session, tenant_id, NodeCreate(
                node_type="APPLIES_TO", title=f"{field}: {fields[field]}"[:500],
                external_ref=f"atlas:{mapping.mapping_id}:{field}", confidence=mapping.confidence,
                attributes={**provenance, "facet_type": field, "not_an_applicability_assessment": True}), commit=False)
            link_nodes(session, tenant_id, EdgeCreate(from_node_id=control.id, to_node_id=node.id,
                edge_type="MAPS_TO", confidence=mapping.confidence, rationale="Human-validated tenant context only",
                metadata_json={"atlas_mapping_id": mapping.mapping_id}), commit=False)
            nodes.append(node.id)
        return nodes
