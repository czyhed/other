"""Track successful provider verification of each individual identity binding."""

import sqlalchemy as sa
from alembic import op

revision = "0002_identity_verification"
down_revision = "0001_roster_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Pre-existing bindings do not prove that their owner has signed in.
    op.add_column(
        "enterprise_identities", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("enterprise_identities", "verified_at")
