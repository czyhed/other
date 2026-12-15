"""Link new model calls to their online usage details; historic values stay null."""

import sqlalchemy as sa
from alembic import op

revision = "0012_model_request_link"
down_revision = "0011_platform_audit"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("usage_calls", sa.Column("request_id", sa.Uuid, nullable=True))
    op.add_column("usage_calls", sa.Column("queue_wait_ms", sa.BigInteger, nullable=True))
    op.create_index("ix_usage_calls_enterprise_request", "usage_calls", ["enterprise_id", "request_id"],
                    postgresql_where=sa.text("request_id IS NOT NULL"))


def downgrade():
    op.drop_index("ix_usage_calls_enterprise_request", table_name="usage_calls")
    op.drop_column("usage_calls", "queue_wait_ms")
    op.drop_column("usage_calls", "request_id")
