"""Operator-only API key provisioning and revocation CLI.

Create a tenant key with:
  python -m app.auth_cli create-key --tenant-id acme --tenant-name "Acme Finance" --key-name integration
The generated secret is printed once. Keep it in a secret manager.
"""

import argparse
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.authorization import SCOPE_CATALOG
from app.auth import create_tenant_key
from app.db import SessionLocal, init_db
from app.models import APIKey, TenantOrganization


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Complyr tenant API keys")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create-key", help="Create an NBFC tenant API key; defaults to read-only scopes")
    create.add_argument("--tenant-id", required=True)
    create.add_argument("--tenant-name", required=True)
    create.add_argument("--registration-number")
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

    list_keys = commands.add_parser("list-keys", help="List key metadata without secrets")
    list_keys.add_argument("--tenant-id", required=True)

    args = parser.parse_args()
    init_db()

    with SessionLocal() as session:
        if args.command == "create-key":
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
        else:
            tenant = session.get(TenantOrganization, args.tenant_id)
            if tenant is None:
                parser.error("Tenant not found")
            keys = session.scalars(
                select(APIKey).where(APIKey.tenant_id == args.tenant_id).order_by(APIKey.created_at)
            ).all()
            for key in keys:
                state = "revoked" if key.revoked_at else "active"
                stored_scopes = getattr(key, "scopes", None)
                scopes = ",".join(stored_scopes if stored_scopes is not None else [])
                print(f"{key.id}\t{key.name}\t{key.permission}\t{scopes}\t{state}\t{key.created_at.isoformat()}")


if __name__ == "__main__":
    main()
