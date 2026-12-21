"""Machine-readable SOC 2 Type II / ISO 27001 / CERT-In / DPDP control mapping."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SecurityControl:
    framework: str
    control_id: str
    title: str
    complyr_artifact: str
    status: str  # IMPLEMENTED_IN_CODE | REQUIRES_CLOUD_AUDIT
    requires_counsel_signoff: bool = False


CONTROL_MATRIX: tuple[SecurityControl, ...] = (
    SecurityControl("SOC2", "CC6.1", "Logical Access & RBAC", "app/auth_middleware.py, app/authorization.py, app/oidc_auth.py", "IMPLEMENTED_IN_CODE"),
    SecurityControl("SOC2", "CC6.6", "SSRF / Boundary Protection", "app/security.py, app/rate_limit.py", "IMPLEMENTED_IN_CODE"),
    SecurityControl("SOC2", "CC7.2", "Monitoring & Alerting", "app/metrics.py, app/alerts_dlq.py, deploy/observability/", "IMPLEMENTED_IN_CODE"),
    SecurityControl("SOC2", "CC8.1", "Change Management & Maker-Checker", "app/maker_checker.py, .github/workflows/", "IMPLEMENTED_IN_CODE"),
    SecurityControl("ISO27001", "A.8.24", "Cryptography & Hash Integrity", "app/audit_vault.py, app/storage.py, app/storage_s3.py", "IMPLEMENTED_IN_CODE"),
    SecurityControl("ISO27001", "A.8.15", "Logging & Traceability", "app/observability.py, deploy/terraform/main.tf", "IMPLEMENTED_IN_CODE"),
    SecurityControl("ISO27001", "A.5.14", "Information Transfer & Privacy", "app/prag/redactor.py, app/prag/policy.py", "IMPLEMENTED_IN_CODE"),
    SecurityControl("CERT-IN", "DIR-2022", "180-Day Rolling Log Retention (India)", "deploy/terraform/variables.tf, deploy/terraform/main.tf", "REQUIRES_CLOUD_AUDIT", requires_counsel_signoff=True),
    SecurityControl("DPDP-2023", "SEC-8", "Reasonable Security Safeguards & PII Redaction", "app/prag/redactor.py, app/prag/ner.py", "REQUIRES_CLOUD_AUDIT", requires_counsel_signoff=True),
    SecurityControl("RBI-IT", "WORM", "Immutable Regulatory & Evidence Retention", "app/storage_s3.py, deploy/terraform/main.tf", "REQUIRES_CLOUD_AUDIT", requires_counsel_signoff=True),
)
