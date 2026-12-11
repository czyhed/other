"""Join the shared employee-auth migration with the candidate's company-skills branch."""

revision = "0005_merge_auth_and_skills"
down_revision = ("0004_employee_auth_generation", "0003_company_skills")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
