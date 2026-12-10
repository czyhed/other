"""Create the enterprise employee roster and verified identity bindings."""

import sqlalchemy as sa
from alembic import op

revision = "0001_roster_identity"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "departments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("external_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.UniqueConstraint(
            "enterprise_id", "external_id", name="uq_departments_enterprise_external"
        ),
        sa.UniqueConstraint("enterprise_id", "id", name="uq_departments_enterprise_id"),
    )
    op.create_table(
        "employees",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("department_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("status", sa.String(9), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'disabled', 'suspended')", name="ck_employees_status"
        ),
        sa.UniqueConstraint("enterprise_id", "id", name="uq_employees_enterprise_id"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "department_id"],
            ["departments.enterprise_id", "departments.id"],
            name="fk_employees_enterprise_department",
        ),
    )
    op.create_table(
        "enterprise_identities",
        sa.Column("provider", sa.String(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), primary_key=True),
        sa.Column("stable_user_id", sa.String(), primary_key=True),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "employee_id"],
            ["employees.enterprise_id", "employees.id"],
            name="fk_identities_enterprise_employee",
        ),
    )


def downgrade() -> None:
    op.drop_table("enterprise_identities")
    op.drop_table("employees")
    op.drop_table("departments")
