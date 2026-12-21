"""Enable PostgreSQL Row-Level Security (RLS) on tenant-scoped tables.

Pairs defense-in-depth database isolation with SQLAlchemy ``tenant_id`` filters.
Set ``SELECT set_config('app.tenant_id', '<tid>', true);`` per transaction.
Safely no-ops on SQLite test engines.
"""
from __future__ import annotations

from alembic import op

revision = "0012_postgres_rls_policies"
down_revision = "0011_atlas_intake"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "graph_nodes",
    "graph_edges",
    "fabric_policies",
    "fabric_journeys",
    "fabric_vendors",
    "fabric_consent_logs",
    "fabric_data_flows",
    "fabric_tickets",
    "fabric_approvals",
    "atlas_imports",
    "atlas_mappings",
    "audit_evidence_entries",
    "audit_evidence_packs",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE IF EXISTS {table} ENABLE ROW LEVEL SECURITY;")
        policy = f"tenant_isolation_{table}"
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table};")
        if table in {"graph_nodes", "graph_edges"}:
            # Allow read of canonical regulatory nodes (__canonical__) alongside own tenant.
            op.execute(
                f"CREATE POLICY {policy} ON {table} "
                "USING (tenant_id = current_setting('app.tenant_id', true) OR tenant_id = '__canonical__');"
            )
        else:
            op.execute(
                f"CREATE POLICY {policy} ON {table} "
                "USING (tenant_id = current_setting('app.tenant_id', true));"
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TENANT_TABLES:
        policy = f"tenant_isolation_{table}"
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table};")
        op.execute(f"ALTER TABLE IF EXISTS {table} DISABLE ROW LEVEL SECURITY;")
