"""Record observed retry links without backfilling historical usage identities."""

import sqlalchemy as sa
from alembic import op

revision = "0014_usage_denial_links"
down_revision = "0013_archive_checkpoints"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("usage_projection_receipts", sa.Column("denial_request_id", sa.Uuid(), nullable=True))
    op.add_column("usage_projection_receipts", sa.Column("denial_witness", sa.LargeBinary(), nullable=True))
    op.create_index(
        "ix_usage_receipts_denial_request", "usage_projection_receipts", ["enterprise_id", "denial_request_id"],
        postgresql_where=sa.text("denial_request_id IS NOT NULL"),
    )


def downgrade():
    op.drop_index("ix_usage_receipts_denial_request", table_name="usage_projection_receipts")
    op.drop_column("usage_projection_receipts", "denial_witness")
    op.drop_column("usage_projection_receipts", "denial_request_id")
