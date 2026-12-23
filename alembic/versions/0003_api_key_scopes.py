"""Add explicit scopes to tenant API keys.

Revision ID: 0003_api_key_scopes
Revises: 0002_api_key_auth
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision: str = "0003_api_key_scopes"
down_revision: Union[str, Sequence[str], None] = "0002_api_key_auth"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


DEFAULT_READ_SCOPES_JSONB = (
    '\'["applicability:read", "diff:read", "documents:read", '
    '"ingestion:read", "orchestration:read", "pipeline:read", '
    '"remediation:read", "verification:read"]\'::jsonb'
)


def upgrade() -> None:
    op.add_column(
        "api_keys",
        sa.Column(
            "scopes",
            JSONB(),
            nullable=False,
            server_default=sa.text(DEFAULT_READ_SCOPES_JSONB),  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        ),
    )


def downgrade() -> None:
    op.drop_column("api_keys", "scopes")
