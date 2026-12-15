"""Record replayable first-login model group selections alongside the roster."""

import sqlalchemy as sa
from alembic import op

revision = "0009_first_login_model_groups"
down_revision = "0008_local_admin_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "first_login_model_groups",
        sa.Column("enterprise_id", sa.String(), primary_key=True),
        sa.Column("employee_id", sa.Uuid(), primary_key=True),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("model_ids", sa.JSON(), nullable=False),
        sa.Column("completed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "employee_id"],
            ["employees.enterprise_id", "employees.id"],
            name="fk_first_login_model_groups_employee",
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    # Run the guard at execution time even for Alembic --sql. Take the drop lock
    # before checking so a concurrent verification cannot add a selection. Completed
    # checkpoints are also required to distinguish recovery from ordinary inheritance.
    op.execute(
        """
        DO $$
        BEGIN
            LOCK TABLE first_login_model_groups IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM first_login_model_groups) THEN
                RAISE EXCEPTION 'Cannot downgrade while first-login checkpoints exist';
            END IF;
            DROP TABLE first_login_model_groups;
        END $$
        """
    )
