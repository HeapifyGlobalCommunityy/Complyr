"""Add explicit tenant to Applicability profile mapping.

Revision ID: 0004_tenant_profile_map
Revises: 0003_api_key_scopes
Create Date: 2026-12-12
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_tenant_profile_map"
down_revision: Union[str, Sequence[str], None] = "0003_api_key_scopes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "tenant_organizations",
        sa.Column("applicability_company_id", sa.String(100), nullable=True),
    )
    op.create_unique_constraint(
        "uq_tenant_organizations_applicability_company_id",
        "tenant_organizations",
        ["applicability_company_id"],
    )
    # Existing working tenants used matching IDs, so preserve their current
    # profile links while making future mappings explicit.
    op.execute(sa.text(
        "UPDATE tenant_organizations SET applicability_company_id = id"
    ))


def downgrade() -> None:
    op.drop_constraint(
        "uq_tenant_organizations_applicability_company_id",
        "tenant_organizations",
        type_="unique",
    )
    op.drop_column("tenant_organizations", "applicability_company_id")
