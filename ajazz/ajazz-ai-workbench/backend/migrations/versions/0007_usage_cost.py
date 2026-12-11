"""Store call-time USD rate snapshots and fixed estimates."""

import sqlalchemy as sa
from alembic import op

revision = "0007_usage_cost"
down_revision = "0006_usage_calls"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("usage_calls", sa.Column("price_version", sa.String(100)))
    op.add_column("usage_calls", sa.Column("input_usd_per_million", sa.Numeric(18, 8)))
    op.add_column("usage_calls", sa.Column("output_usd_per_million", sa.Numeric(18, 8)))
    op.add_column("usage_calls", sa.Column("cost_usd", sa.Numeric(38, 14)))


def downgrade():
    op.drop_column("usage_calls", "cost_usd")
    op.drop_column("usage_calls", "output_usd_per_million")
    op.drop_column("usage_calls", "input_usd_per_million")
    op.drop_column("usage_calls", "price_version")
