"""Operator-only API key provisioning and revocation CLI.

Create a tenant key with:
  python -m app.auth_cli create-key --tenant-id acme --tenant-name "Acme Finance" --key-name integration
The generated secret is printed once. Keep it in a secret manager.
"""

import argparse
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.authorization import SCOPE_CATALOG
from app.auth import (
    create_tenant_key,
    link_tenant_to_applicability_profile,
    prepare_tenant_key_rotation,
    set_tenant_active,
)
from app.db import SessionLocal, init_db
from app.models import APIKey, TenantOrganization


def _key_state(key: APIKey, now: datetime | None = None) -> str:
    if key.revoked_at is not None:
        return "revoked"
    now = now or datetime.now(timezone.utc)
    if key.expires_at is not None:
        expires_at = key.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            return "expired"
    return "active"


def _timestamp(value: datetime | None) -> str:
    return value.isoformat() if value is not None else "-"


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Complyr tenant API keys")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create-key", help="Create an NBFC tenant API key; defaults to read-only scopes")
    create.add_argument("--tenant-id", required=True)
    create.add_argument("--tenant-name", required=True)
    create.add_argument("--registration-number")
    create.add_argument(
        "--applicability-company-id",
        help="Explicit SQLite company profile linked to this tenant for the Applicability service",
    )
    create.add_argument("--key-name", required=True)
    create.add_argument("--created-by", help="Operator identifier for the provisioning audit trail")
    create.add_argument("--expires-in-days", type=int)
    create.add_argument(
        "--scope",
        action="append",
        choices=sorted(SCOPE_CATALOG),
        help="Granted scope; repeat to grant multiple scopes. Omitting it grants all read scopes.",
    )

    revoke = commands.add_parser("revoke-key", help="Revoke an API key by its non-secret key ID")
    revoke.add_argument("--key-id", required=True)

    rotate = commands.add_parser(
        "rotate-key",
        help="Create a same-tenant replacement with the same scopes; revoke the old key after verification",
    )
    rotate.add_argument("--key-id", required=True)
    rotate.add_argument("--key-name", required=True)
    rotate.add_argument("--created-by", help="Operator identifier for the provisioning audit trail")
    rotate.add_argument("--expires-in-days", type=int)

    list_keys = commands.add_parser("list-keys", help="List key metadata without secrets")
    list_keys.add_argument("--tenant-id", required=True)

    link_profile = commands.add_parser(
        "link-applicability-profile",
        help="Set or correct a tenant's linked Applicability company profile",
    )
    link_profile.add_argument("--tenant-id", required=True)
    link_profile.add_argument("--company-id", required=True)

    deactivate = commands.add_parser("deactivate-tenant", help="Suspend all API keys for an NBFC tenant")
    deactivate.add_argument("--tenant-id", required=True)

    activate = commands.add_parser("activate-tenant", help="Restore authentication for an active NBFC tenant")
    activate.add_argument("--tenant-id", required=True)

    commands.add_parser("list-tenants", help="List NBFC tenants and their access status")

    args = parser.parse_args()
    init_db()

    with SessionLocal() as session:
        if args.command == "list-tenants":
            tenants = session.scalars(
                select(TenantOrganization).order_by(TenantOrganization.id)
            ).all()
            print("TENANT_ID\tNAME\tSTATUS\tAPPLICABILITY_PROFILE")
            for tenant in tenants:
                status = "active" if tenant.is_active else "inactive"
                profile_id = tenant.applicability_company_id or "-"
                print(f"{tenant.id}\t{tenant.name}\t{status}\t{profile_id}")
        elif args.command == "create-key":
            if args.expires_in_days is not None and args.expires_in_days < 1:
                parser.error("--expires-in-days must be at least 1")
            expires_at = (
                datetime.now(timezone.utc) + timedelta(days=args.expires_in_days)
                if args.expires_in_days is not None else None
            )
            raw_key = create_tenant_key(
                session,
                tenant_id=args.tenant_id,
                tenant_name=args.tenant_name,
                registration_number=args.registration_number,
                key_name=args.key_name,
                created_by=args.created_by,
                expires_at=expires_at,
                scopes=args.scope,
                applicability_company_id=args.applicability_company_id,
            )
            print("API key (shown once):")
            print(raw_key)
            print("Store it securely; it cannot be retrieved from Complyr.")
        elif args.command == "revoke-key":
            key = session.get(APIKey, args.key_id)
            if key is None:
                parser.error("API key not found")
            if key.revoked_at is None:
                key.revoked_at = datetime.now(timezone.utc)
                session.commit()
            print(f"Revoked key {key.id} for tenant {key.tenant_id}.")
        elif args.command == "rotate-key":
            if args.expires_in_days is not None and args.expires_in_days < 1:
                parser.error("--expires-in-days must be at least 1")
            expires_at = (
                datetime.now(timezone.utc) + timedelta(days=args.expires_in_days)
                if args.expires_in_days is not None else None
            )
            try:
                raw_key, old_key = prepare_tenant_key_rotation(
                    session,
                    key_id=args.key_id,
                    replacement_name=args.key_name,
                    created_by=args.created_by,
                    expires_at=expires_at,
                )
            except ValueError as exc:
                parser.error(str(exc))
            replacement_id = raw_key[len("cmp_live_"):].split(".", 1)[0]
            print(f"Created replacement key {replacement_id} for tenant {old_key.tenant_id}.")
            print(f"Old key {old_key.id} remains active. Verify the replacement, then revoke it with revoke-key.")
            print("Replacement API key (shown once):")
            print(raw_key)
            print("Store it securely; it cannot be retrieved from Complyr.")
        elif args.command == "list-keys":
            tenant = session.get(TenantOrganization, args.tenant_id)
            if tenant is None:
                parser.error("Tenant not found")
            keys = session.scalars(
                select(APIKey).where(APIKey.tenant_id == args.tenant_id).order_by(APIKey.created_at)
            ).all()
            print("KEY_ID\tNAME\tPERMISSION\tSCOPES\tPROFILE\tSTATE\tCREATED_AT\tEXPIRES_AT\tLAST_USED_AT\tREVOKED_AT")
            for key in keys:
                state = _key_state(key)
                stored_scopes = getattr(key, "scopes", None)
                scopes = ",".join(stored_scopes if stored_scopes is not None else [])
                profile_id = tenant.applicability_company_id or "-"
                print(
                    f"{key.id}\t{key.name}\t{key.permission}\t{scopes}\t{profile_id}"
                    f"\t{state}\t{_timestamp(key.created_at)}\t{_timestamp(key.expires_at)}"
                    f"\t{_timestamp(key.last_used_at)}\t{_timestamp(key.revoked_at)}"
                )
        elif args.command == "link-applicability-profile":
            try:
                link_tenant_to_applicability_profile(
                    session,
                    tenant_id=args.tenant_id,
                    applicability_company_id=args.company_id,
                )
            except ValueError as exc:
                parser.error(str(exc))
            print(f"Linked tenant {args.tenant_id} to Applicability profile {args.company_id}.")
        else:
            is_active = args.command == "activate-tenant"
            try:
                tenant = set_tenant_active(session, tenant_id=args.tenant_id, is_active=is_active)
            except ValueError as exc:
                parser.error(str(exc))
            state = "active" if tenant.is_active else "inactive"
            key_state = "accepted" if tenant.is_active else "rejected"
            print(f"Tenant {tenant.id} is {state}; its API keys are {key_state} unless individually expired or revoked.")


if __name__ == "__main__":
    main()
