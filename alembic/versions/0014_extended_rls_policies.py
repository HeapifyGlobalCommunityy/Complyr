"""Extend PostgreSQL Row-Level Security (RLS) to remaining tenant-owned tables.

Revision ID: 0014_extended_rls_policies
Revises: 0013_market_standard_assurance

Pairs with ``app.db.set_tenant_context(session, tenant_id)``.
Safely no-ops on non-PostgreSQL engines (e.g. SQLite test databases).
"""
from __future__ import annotations

from alembic import op

revision = "0014_extended_rls_policies"
down_revision = "0013_market_standard_assurance"
branch_labels = None
depends_on = None

EXTENDED_TENANT_TABLES = (
    "pipeline_runs",
    "verification_records",
    "remediation_plans",
    "remediation_decisions",
    "remediation_actions",
    "remediation_resolution_evidence",
    "reg_tenant_profiles",
    "reg_assessments",
    "export_bundles",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in EXTENDED_TENANT_TABLES:
        policy = f"tenant_isolation_{table}"
        op.execute(f"ALTER TABLE IF EXISTS {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table};")
        if table == "remediation_decisions":
            op.execute(
                f"CREATE POLICY {policy} ON {table} "
                "USING (EXISTS ("
                "SELECT 1 FROM remediation_plans rp "
                "WHERE rp.remediation_id = remediation_decisions.remediation_id "
                "AND rp.tenant_id = current_setting('app.tenant_id', true)"
                "));"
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
    for table in EXTENDED_TENANT_TABLES:
        policy = f"tenant_isolation_{table}"
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table};")
        op.execute(f"ALTER TABLE IF EXISTS {table} DISABLE ROW LEVEL SECURITY;")
