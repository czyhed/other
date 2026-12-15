"""Keep monthly archive receipts on the source database."""

import sqlalchemy as sa
from alembic import op

revision = "0013_archive_checkpoints"
down_revision = "0012_model_request_link"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "archive_checkpoints",
        sa.Column("month", sa.Date(), primary_key=True),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("batch", sa.String(), nullable=False),
    )
    op.create_table(
        "archive_publications",
        sa.Column("dataset_id", sa.Uuid(), primary_key=True),
        sa.Column("month", sa.Date(), primary_key=True),
        sa.Column("batch", sa.String(), primary_key=True),
    )


def downgrade():
    op.drop_table("archive_publications")
    op.drop_table("archive_checkpoints")
