"""Add isolated ordinary administrator account authorization."""

import sqlalchemy as sa
from alembic import op

revision = "0008_local_admin_accounts"
down_revision = "0007_usage_cost"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "admin_accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("enterprise_id", sa.String(128), nullable=False),
        sa.Column("username", sa.String(128), nullable=False),
        sa.Column("verifier", sa.String(128), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("stable_user_id", sa.String(256), nullable=True),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column(
            "changed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("enterprise_id", "username", name="uq_admin_account_username"),
        sa.UniqueConstraint("enterprise_id", "stable_user_id", name="uq_admin_account_dingtalk"),
        sa.CheckConstraint("generation >= 1", name="ck_admin_account_generation"),
    )


def downgrade():
    op.drop_table("admin_accounts")
