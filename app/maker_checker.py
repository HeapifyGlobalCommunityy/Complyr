"""Maker-checker separation of duties for regulated remediation approvals."""
from __future__ import annotations

from app.atlas.extensions import ATLAS_REVIEWER_ROLES


class MakerCheckerViolation(PermissionError):
    """Raised when an approval violates maker-checker separation of duties."""


def enforce_maker_checker(
    *,
    maker_id: str,
    checker_id: str,
    checker_roles: list[str] | set[str] | frozenset[str],
    high_risk: bool = False,
) -> None:
    maker = (maker_id or "").strip().lower()
    checker = (checker_id or "").strip().lower()
    if not maker or not checker:
        raise MakerCheckerViolation("Both maker_id and checker_id are required for audit traceability.")
    if maker == checker:
        raise MakerCheckerViolation("Self-approval is prohibited (maker_id must differ from checker_id).")
    roles = {str(r).strip().upper() for r in checker_roles if str(r).strip()}
    if not (roles & ATLAS_REVIEWER_ROLES):
        raise MakerCheckerViolation("Checker does not hold an approved compliance reviewer role.")
    if high_risk and not (roles & {"CHIEF_RISK_OFFICER", "GENERAL_COUNSEL", "HEAD_OF_COMPLIANCE"}):
        raise MakerCheckerViolation("High-risk approvals require CRO, General Counsel, or Head of Compliance.")
