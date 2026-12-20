"""Atlas source artifacts and confidence-scored draft mappings.

Graph publication uses the existing graph/fabric tables, not a parallel graph.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011_atlas_intake"
down_revision = "0010_postgres_orchestration"
branch_labels = None
depends_on = None


def upgrade():
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table("atlas_imports",
        sa.Column("import_id", sa.String(80), primary_key=True),
        sa.Column("tenant_id", sa.String(100), nullable=False),
        sa.Column("import_key", sa.String(64), nullable=False),
        sa.Column("filename", sa.String(200), nullable=False),
        sa.Column("source_kind", sa.String(40), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("content_bytes", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("parser_version", sa.String(40), nullable=False),
        sa.Column("diagnostics", json_type, nullable=False),
        sa.Column("error", sa.String(300)),
        sa.Column("lease_token", sa.String(32)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "import_key", name="uq_atlas_import_key"))
    op.create_index("ix_atlas_imports_tenant_id", "atlas_imports", ["tenant_id"])
    op.create_index("ix_atlas_imports_status", "atlas_imports", ["status"])
    op.create_table("atlas_mappings",
        sa.Column("mapping_id", sa.String(80), primary_key=True),
        sa.Column("import_id", sa.String(80), sa.ForeignKey("atlas_imports.import_id"), nullable=False),
        sa.Column("tenant_id", sa.String(100), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("payload_json", json_type, nullable=False),
        sa.Column("review_json", json_type),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_atlas_mappings_import_id", "atlas_mappings", ["import_id"])
    op.create_index("ix_atlas_mappings_tenant_id", "atlas_mappings", ["tenant_id"])


def downgrade():
    op.drop_table("atlas_mappings")
    op.drop_table("atlas_imports")
