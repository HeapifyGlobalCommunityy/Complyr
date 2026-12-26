"""Builds tamper-evident Regulator/Board PDF+ZIP evidence packs with SHA-256 manifests.

Uses ``reportlab`` for pure-Python PDF generation (works identically on Windows
and slim Linux containers without native GTK/Cairo OS dependencies). Falls back
to a plain-text UTF-8 PDF-free summary only if ``reportlab`` is unavailable.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import select

from app.prag.redactor import PIIRedactor
from regulatory.orm_models import (
    ExportBundleRecord,
    RegAssessmentRecord,
    RegAuditEventRecord,
    RegObligationRecord,
    RegRegulationRecord,
)

EXPORT_STORAGE_DIR = os.getenv("EXPORT_STORAGE_DIR", "/data/exports")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, indent=2, default=str).encode("utf-8")


def _redact_recursive(value: Any, redactor: PIIRedactor) -> Any:
    if isinstance(value, str):
        return redactor.redact(value).redacted_text
    if isinstance(value, list):
        return [_redact_recursive(v, redactor) for v in value]
    if isinstance(value, dict):
        return {k: _redact_recursive(v, redactor) for k, v in value.items()}
    return value


class ExportStorage(Protocol):
    """Protocol allowing seamless swap from local immutable disk to S3 Object Lock."""
    def put(self, key: str, content: bytes) -> str: ...
    def get(self, key: str, *, expected_sha256: str | None = None) -> bytes: ...


class LocalExportStorage:
    """Atomic write-once local storage with path-traversal protection and SHA-256 verification."""

    def __init__(self, root_dir: str | None = None):
        self._root = Path(root_dir or EXPORT_STORAGE_DIR).resolve()

    def _resolve(self, key: str) -> Path:
        target = (self._root / key).resolve()
        if self._root not in target.parents:
            raise ValueError("Invalid export storage path")
        return target

    def put(self, key: str, content: bytes) -> str:
        digest = _sha256_bytes(content)
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if _sha256_bytes(target.read_bytes()) != digest:
                raise ValueError("Refusing to overwrite immutable export bundle")
            return digest
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        try:
            tmp.write_bytes(content)
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        return digest

    def get(self, key: str, *, expected_sha256: str | None = None) -> bytes:
        data = self._resolve(key).read_bytes()
        if expected_sha256 and _sha256_bytes(data) != expected_sha256:
            raise ValueError(f"Export integrity check failed for {key}: SHA-256 mismatch")
        return data


def _render_pdf(
    *,
    export_id: str,
    tenant_id: str,
    title: str,
    export_type: str,
    generated_at: str,
    regulations: list[dict[str, Any]],
    obligations: list[dict[str, Any]],
    assessments: list[dict[str, Any]],
    audit_events: list[dict[str, Any]],
    pii_redacted: bool,
) -> tuple[bytes, str]:
    """Render an executive compliance report PDF via ReportLab; returns ``(bytes, filename)``."""
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4, title=title)
        styles = getSampleStyleSheet()
        story = [
            Paragraph(title, styles["Title"]),
            Spacer(1, 8),
            Paragraph(
                f"<b>Export ID:</b> {export_id}<br/>"
                f"<b>Tenant:</b> {tenant_id}<br/>"
                f"<b>Type:</b> {export_type}<br/>"
                f"<b>Generated (UTC):</b> {generated_at}<br/>"
                f"<b>PII Redacted:</b> {'Yes' if pii_redacted else 'No (authorized)'}",
                styles["Normal"],
            ),
            Spacer(1, 14),
            Paragraph("Executive Summary", styles["Heading2"]),
            Paragraph(
                f"Regulations included: {len(regulations)} | "
                f"Obligations: {len(obligations)} | "
                f"Compliance Checks: {len(assessments)} | "
                f"Audit Events: {len(audit_events)}",
                styles["Normal"],
            ),
            Spacer(1, 12),
            Paragraph("Notice", styles["Heading2"]),
            Paragraph(
                "This pack is compiled from Complyr's versioned regulatory records and "
                "hash-logged audit events. Verify every artifact against manifest.json. "
                "Complyr does not claim RBI endorsement, approval, or direct integration.",
                styles["Italic"],
            ),
        ]
        if regulations:
            story.append(Spacer(1, 12))
            story.append(Paragraph("Regulations", styles["Heading2"]))
            for reg in regulations[:25]:
                reg_title = str(reg.get("title", reg.get("id", "Untitled")))[:200]
                story.append(Paragraph(f"- {reg_title} (ID: {reg.get('id', 'n/a')})", styles["Normal"]))
        if assessments:
            story.append(Spacer(1, 12))
            story.append(Paragraph("Recent Compliance Checks", styles["Heading2"]))
            for chk in assessments[:25]:
                story.append(
                    Paragraph(
                        f"- {chk.get('check_id', 'n/a')}: status={chk.get('status', 'UNKNOWN')}",
                        styles["Normal"],
                    )
                )
        doc.build(story)
        return buf.getvalue(), "report.pdf"
    except ImportError:
        text = (
            f"{title}\n"
            f"Export ID: {export_id}\nTenant: {tenant_id}\nGenerated: {generated_at}\n"
            f"Regulations: {len(regulations)}\nObligations: {len(obligations)}\n"
            f"Assessments: {len(assessments)}\nAudit Events: {len(audit_events)}\n"
        )
        return text.encode("utf-8"), "report.txt"


def create_export_bundle(
    *,
    session_factory,
    storage: ExportStorage,
    tenant_id: str,
    title: str,
    export_type: str = "regulator_pack",
    requested_by: str | None = None,
    redact_pii: bool = True,
    redactor: PIIRedactor | None = None,
) -> ExportBundleRecord:
    """Compile tenant regulations, obligations, assessments, and audit events into an immutable ZIP."""
    if not tenant_id or not tenant_id.strip():
        raise ValueError("tenant_id is required")

    now = datetime.now(timezone.utc)
    export_id = f"EXP-{uuid.uuid4().hex[:12].upper()}"
    active_redactor = redactor or PIIRedactor.from_env()

    with session_factory() as session:
        regulations = [
            r.payload_json
            for r in session.scalars(
                select(RegRegulationRecord).where(RegRegulationRecord.tenant_id == tenant_id)
            ).all()
        ]
        obligations = [
            r.payload_json
            for r in session.scalars(
                select(RegObligationRecord).where(RegObligationRecord.tenant_id == tenant_id)
            ).all()
        ]
        assessments = [
            r.result_json
            for r in session.scalars(
                select(RegAssessmentRecord).where(RegAssessmentRecord.tenant_id == tenant_id)
            ).all()
        ]
        audit_events = [
            r.payload_json
            for r in session.scalars(
                select(RegAuditEventRecord)
                .where(RegAuditEventRecord.tenant_id == tenant_id)
                .order_by(RegAuditEventRecord.id.asc())
            ).all()
        ]

    if redact_pii:
        regulations = _redact_recursive(regulations, active_redactor)
        obligations = _redact_recursive(obligations, active_redactor)
        assessments = _redact_recursive(assessments, active_redactor)
        audit_events = _redact_recursive(audit_events, active_redactor)

    pdf_bytes, report_filename = _render_pdf(
        export_id=export_id,
        tenant_id=tenant_id,
        title=title,
        export_type=export_type,
        generated_at=now.isoformat(),
        regulations=regulations,
        obligations=obligations,
        assessments=assessments,
        audit_events=audit_events,
        pii_redacted=redact_pii,
    )

    artifacts: dict[str, bytes] = {
        report_filename: pdf_bytes,
        "data/regulations.json": _canonical_json_bytes(regulations),
        "data/obligations.json": _canonical_json_bytes(obligations),
        "data/assessments.json": _canonical_json_bytes(assessments),
        "data/audit_events.json": _canonical_json_bytes(audit_events),
    }
    manifest = {
        "export_id": export_id,
        "tenant_id": tenant_id,
        "export_type": export_type,
        "title": title,
        "generated_at": now.isoformat(),
        "pii_redacted": redact_pii,
        "files": {name: _sha256_bytes(blob) for name, blob in sorted(artifacts.items())},
    }
    manifest_bytes = _canonical_json_bytes(manifest)

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, blob in sorted(artifacts.items()):
            zf.writestr(name, blob)
        zf.writestr("manifest.json", manifest_bytes)
    zip_bytes = zip_buf.getvalue()

    object_key = f"{tenant_id}/{export_id}.zip"
    bundle_sha256 = storage.put(object_key, zip_bytes)

    record = ExportBundleRecord(
        export_id=export_id,
        tenant_id=tenant_id,
        export_type=export_type,
        title=title,
        object_key=object_key,
        bundle_sha256=bundle_sha256,
        size_bytes=len(zip_bytes),
        pii_redacted=redact_pii,
        requested_by=requested_by,
        manifest_json=manifest,
        created_at=now,
    )
    with session_factory() as session:
        session.add(record)
        session.commit()
        session.refresh(record)
    return record


def verify_export_bundle(record: ExportBundleRecord, storage: ExportStorage) -> dict[str, Any]:
    """Verify both outer ZIP SHA-256 and every inner file hash listed in manifest.json."""
    try:
        zip_bytes = storage.get(record.object_key, expected_sha256=record.bundle_sha256)
    except Exception as exc:
        return {"export_id": record.export_id, "valid": False, "error": str(exc)}

    mismatches: list[str] = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as exc:
            return {"export_id": record.export_id, "valid": False, "error": f"Invalid manifest: {exc}"}
        for name, expected in manifest.get("files", {}).items():
            try:
                actual = _sha256_bytes(zf.read(name))
                if actual != expected:
                    mismatches.append(name)
            except KeyError:
                mismatches.append(f"{name} (missing)")

    return {
        "export_id": record.export_id,
        "valid": len(mismatches) == 0,
        "bundle_sha256": record.bundle_sha256,
        "mismatches": mismatches,
    }
