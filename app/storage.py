"""Immutable PDF storage with atomic write-once semantics and SHA-256 verification."""
import hashlib
import os
from pathlib import Path

from app.config import settings


def _safe_target(key: str) -> Path:
    root = Path(settings.document_storage_dir).resolve()
    target = (root / key).resolve()
    if root not in target.parents:
        raise ValueError("Invalid document storage path")
    return target


def put_pdf(key: str, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()
    target = _safe_target(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("Refusing to overwrite immutable PDF with different content")
        return digest

    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(content)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return digest


def read_pdf(key: str, *, expected_sha256: str | None = None) -> bytes:
    data = _safe_target(key).read_bytes()
    if expected_sha256 and hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ValueError(f"Integrity check failed for {key}: SHA-256 mismatch")
    return data
