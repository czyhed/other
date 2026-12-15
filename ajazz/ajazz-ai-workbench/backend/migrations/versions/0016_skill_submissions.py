"""Stage immutable packages for review without modifying existing releases."""

import sqlalchemy as sa
from alembic import op

revision = "0016_skill_submissions"
down_revision = "0015_usage_denial_aliases"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "company_skill_submissions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("employee_id", sa.Uuid()),
        sa.Column("submitter", sa.String(), nullable=False),
        sa.Column("skill_name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("version", sa.String(), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary()),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_passed", sa.Boolean()),
        sa.Column("content_reviewer", sa.String()),
        sa.Column("security_passed", sa.Boolean()),
        sa.Column("security_reviewer", sa.String()),
        sa.Column("rejection_reason", sa.String()),
        sa.Column("release_id", sa.Uuid(), sa.ForeignKey("company_skill_releases.id"), unique=True),
        sa.CheckConstraint("status IN ('pending','published','rejected','withdrawn')"),
        sa.CheckConstraint("(status = 'pending') = (content IS NOT NULL)"),
        sa.CheckConstraint("(status IN ('published','withdrawn')) = (release_id IS NOT NULL)"),
        sa.CheckConstraint("(status = 'rejected') = (rejection_reason IS NOT NULL)"),
        sa.CheckConstraint(
            "release_id IS NULL OR (content_passed IS TRUE AND security_passed IS TRUE)"
        ),
    )
    op.create_index(
        "ix_skill_submission_owner",
        "company_skill_submissions",
        ["enterprise_id", "employee_id", "submitted_at"],
    )
    op.execute("""CREATE FUNCTION skill_submission_immutable() RETURNS trigger AS $$
    BEGIN
      IF (NEW.id, NEW.enterprise_id, NEW.employee_id, NEW.submitter, NEW.skill_name,
          NEW.description, NEW.version, NEW.sha256, NEW.size_bytes, NEW.submitted_at)
         IS DISTINCT FROM
         (OLD.id, OLD.enterprise_id, OLD.employee_id, OLD.submitter, OLD.skill_name,
          OLD.description, OLD.version, OLD.sha256, OLD.size_bytes, OLD.submitted_at)
         OR (NEW.content IS NOT NULL AND NEW.content IS DISTINCT FROM OLD.content)
         OR (OLD.status <> 'pending' AND NOT (
              OLD.status = 'published' AND NEW.status = 'withdrawn'
              AND (to_jsonb(OLD) - 'status') = (to_jsonb(NEW) - 'status'))) THEN
        RAISE EXCEPTION 'immutable skill submission';
      END IF;
      RETURN NEW;
    END; $$ LANGUAGE plpgsql""")
    op.execute("""CREATE TRIGGER skill_submission_immutable BEFORE UPDATE ON company_skill_submissions
                  FOR EACH ROW EXECUTE FUNCTION skill_submission_immutable()""")


def downgrade():
    op.drop_table("company_skill_submissions")
    op.execute("DROP FUNCTION skill_submission_immutable()")
