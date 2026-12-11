"""Store metadata for enterprise call reports."""

import sqlalchemy as sa
from alembic import op

revision = "0006_usage_calls"
down_revision = "0005_merge_auth_and_skills"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "usage_calls",
        sa.Column("enterprise_id", sa.String(256), primary_key=True),
        sa.Column("call_id", sa.Uuid(), primary_key=True),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("department_id", sa.Uuid(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model_id", sa.String(256), nullable=False),
        sa.Column("dispatched", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("duration_ms", sa.BigInteger()),
        sa.Column("error_category", sa.String()),
        sa.Column("input_tokens", sa.BigInteger()),
        sa.Column("output_tokens", sa.BigInteger()),
        sa.Column("total_tokens", sa.BigInteger()),
        sa.Column("usage_status", sa.String(), nullable=False),
    )
    op.create_index(
        "ix_usage_calls_enterprise_started_call",
        "usage_calls",
        ["enterprise_id", "started_at", "call_id"],
    )
    op.create_index(
        "ix_usage_calls_enterprise_employee_started",
        "usage_calls",
        ["enterprise_id", "employee_id", "started_at"],
    )
    op.create_index(
        "ix_usage_calls_enterprise_department_started",
        "usage_calls",
        ["enterprise_id", "department_id", "started_at"],
    )


def downgrade():
    op.drop_table("usage_calls")
