"""Native immutable company skill releases."""

import sqlalchemy as sa
from alembic import op

revision = "0003_company_skills"
down_revision = "0002_identity_verification"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "company_skill_releases",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("skill_name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("version", sa.String(), nullable=False),
        sa.Column("department_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("signature", sa.String(), nullable=False),
        sa.Column("signing_key_id", sa.String(), nullable=False),
        sa.Column("public_key", sa.String(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "enterprise_id", "skill_name", "version", name="uq_company_skill_version"
        ),
        sa.CheckConstraint("status IN ('published','withdrawn')", name="ck_company_skill_status"),
    )
    # Enforce immutability at storage too, including accidental later route writes.
    op.execute("""CREATE FUNCTION company_skill_immutable() RETURNS trigger AS $$
    BEGIN
      IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status')
         OR (OLD.status = 'withdrawn' AND NEW.status <> 'withdrawn') THEN
        RAISE EXCEPTION 'immutable company skill release';
      END IF;
      RETURN NEW;
    END; $$ LANGUAGE plpgsql""")
    op.execute("""CREATE TRIGGER company_skill_immutable BEFORE UPDATE ON company_skill_releases
                  FOR EACH ROW EXECUTE FUNCTION company_skill_immutable()""")


def downgrade():
    op.drop_table("company_skill_releases")
    op.execute("DROP FUNCTION company_skill_immutable()")
