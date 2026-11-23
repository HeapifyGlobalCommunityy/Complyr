from pathlib import Path

from app.config import settings


def put_pdf(key: str, content: bytes):
    root = Path(settings.document_storage_dir).resolve()
    target = (root / key).resolve()
    if root not in target.parents:
        raise ValueError("Invalid document storage path")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def read_pdf(key: str) -> bytes:
    root = Path(settings.document_storage_dir).resolve()
    target = (root / key).resolve()
    if root not in target.parents:
        raise ValueError("Invalid document storage path")
    return target.read_bytes()
