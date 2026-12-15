"""Unified audit rows and independent idempotent projection metadata."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011_platform_audit"
down_revision = "0010_usage_projection_receipts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger, primary_key=True),
        *(
            sa.Column(name, sa.String, nullable=False)
            for name in ("category", "action", "actor_id", "actor_role", "resource_type")
        ),
        sa.Column("resource_id", sa.String),
        sa.Column("result", sa.String, nullable=False),
        sa.Column("detail_json", JSONB, nullable=False),
        sa.Column("ip", sa.String),
        sa.Column("request_id", sa.String),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_category_time", "audit_log", ["category", "created_at"])
    op.create_index("ix_audit_actor_time", "audit_log", ["actor_id", "created_at"])
    op.create_index(
        "ix_audit_resource_time", "audit_log", ["resource_type", "resource_id", "created_at"]
    )
    op.create_table(
        "audit_projection_receipts",
        sa.Column("enterprise_id", sa.String, primary_key=True),
        sa.Column("event_id", sa.Uuid, primary_key=True),
    )

    op.create_table(
        "audit_projection_outbox",
        sa.Column("event_id", sa.Uuid, primary_key=True),
        sa.Column("enterprise_id", sa.String, nullable=False),
        sa.Column("payload", sa.String, nullable=False),
    )


def downgrade():
    op.drop_table("audit_projection_outbox")
    op.drop_table("audit_projection_receipts")
    op.drop_table("audit_log")
