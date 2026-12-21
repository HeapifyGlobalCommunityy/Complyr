"""AWS S3 / S3-compatible immutable storage adapter with Object Lock (WORM).

Enforces India-resident regions (``ap-south-1``, ``ap-south-2``) by default and
verifies SHA-256 digests on read so raw regulatory PDFs and export bundles are
tamper-evident at the infrastructure layer. ``boto3`` is imported lazily so
local/host installs remain lightweight.
"""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta, timezone

INDIA_S3_REGIONS: frozenset[str] = frozenset({"ap-south-1", "ap-south-2"})


class S3WormStorage:
    """Write-once S3 storage with Object Lock retention enforcement."""

    def __init__(
        self,
        bucket: str,
        *,
        region: str = "ap-south-1",
        retention_days: int = 365 * 7,
        lock_mode: str = "GOVERNANCE",
        require_india_region: bool = True,
        client=None,
    ) -> None:
        if not bucket or not bucket.strip():
            raise ValueError("S3 bucket name is required")
        if require_india_region and region not in INDIA_S3_REGIONS:
            raise ValueError(f"S3 region '{region}' is outside approved India regions {sorted(INDIA_S3_REGIONS)}")
        mode = lock_mode.upper()
        if mode not in {"GOVERNANCE", "COMPLIANCE"}:
            raise ValueError("lock_mode must be 'GOVERNANCE' or 'COMPLIANCE'")
        self.bucket = bucket.strip()
        self.region = region
        self.retention_days = max(1, int(retention_days))
        self.lock_mode = mode
        if client is None:
            import boto3

            self._client = boto3.client("s3", region_name=self.region)
        else:
            self._client = client

    @classmethod
    def from_env(cls) -> "S3WormStorage":
        return cls(
            bucket=os.getenv("S3_BUCKET", ""),
            region=os.getenv("AWS_REGION", "ap-south-1"),
            retention_days=int(os.getenv("S3_OBJECT_LOCK_DAYS", str(365 * 7))),
            lock_mode=os.getenv("S3_OBJECT_LOCK_MODE", "GOVERNANCE"),
        )

    def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/pdf") -> str:
        digest = hashlib.sha256(data).hexdigest()
        retain_until = datetime.now(timezone.utc) + timedelta(days=self.retention_days)
        self._client.put_object(
            Bucket=self.bucket,
            Key=key.lstrip("/"),
            Body=data,
            ContentType=content_type,
            Metadata={"sha256": digest},
            ObjectLockMode=self.lock_mode,
            ObjectLockRetainUntilDate=retain_until,
        )
        return digest

    def get_bytes(self, key: str, *, expected_sha256: str | None = None) -> bytes:
        resp = self._client.get_object(Bucket=self.bucket, Key=key.lstrip("/"))
        data = resp["Body"].read()
        if expected_sha256:
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256:
                raise ValueError(f"Integrity check failed for s3://{self.bucket}/{key}: expected {expected_sha256}, got {actual}")
        return data
