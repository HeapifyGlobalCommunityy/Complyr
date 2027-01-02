"""Persist opt-in subscriptions and registered source-bound regulatory inputs."""
from alembic import op
import sqlalchemy as sa

revision = "0017_orchestration_integrations"
down_revision = "0016_kyc_case_files"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("orchestration_subscriptions",
        sa.Column("tenant_id", sa.String(100), sa.ForeignKey("tenant_organizations.id"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("enrolled_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False))
    op.create_table("orchestration_regulatory_inputs",
        sa.Column("workflow_id", sa.Text(), sa.ForeignKey("orchestration_runs.workflow_id"), primary_key=True),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("registered_by", sa.String(100), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False))


def downgrade():
    op.drop_table("orchestration_regulatory_inputs")
    op.drop_table("orchestration_subscriptions")
