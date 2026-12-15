"""Track committed usage deliveries for replay reconciliation."""

import sqlalchemy as sa
from alembic import op

revision = "0010_usage_projection_receipts"
down_revision = "0009_first_login_model_groups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "usage_projection_receipts",
        sa.Column("enterprise_id", sa.String(256), nullable=False),
        sa.Column("event_id", sa.String(41), nullable=False),
        sa.Column("stream_id", sa.String(41), nullable=False),
        sa.Column("call_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("enterprise_id", "event_id"),
    )


def downgrade() -> None:
    op.drop_table("usage_projection_receipts")
