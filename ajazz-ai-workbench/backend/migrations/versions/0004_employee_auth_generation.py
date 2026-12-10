"""Invalidate employee credentials in the same transaction that withdraws authority."""

import sqlalchemy as sa
from alembic import op

revision = "0004_employee_auth_generation"
down_revision = "0002_identity_verification"
branch_labels = None
depends_on = None


def upgrade():
    # Existing sessions and pending exchanges predate this field and represent generation zero.
    op.add_column(
        "employees", sa.Column("auth_generation", sa.Integer(), nullable=False, server_default="0")
    )
    op.execute("""
        CREATE FUNCTION advance_employee_auth_generation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.auth_generation := OLD.auth_generation + 1;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER employee_access_withdrawn BEFORE UPDATE OF status ON employees
        FOR EACH ROW WHEN (OLD.status = 'active' AND NEW.status <> 'active')
        EXECUTE FUNCTION advance_employee_auth_generation()
    """)
    op.execute("""
        CREATE FUNCTION revoke_old_identity_sessions() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.verified_at IS NOT NULL AND (TG_OP = 'DELETE' OR NEW.verified_at IS NULL OR
                (OLD.employee_id, OLD.provider, OLD.enterprise_id, OLD.stable_user_id) IS DISTINCT FROM
                (NEW.employee_id, NEW.provider, NEW.enterprise_id, NEW.stable_user_id)) THEN
                UPDATE employees SET auth_generation = auth_generation + 1
                WHERE id = OLD.employee_id AND enterprise_id = OLD.enterprise_id;
            END IF;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER verified_identity_withdrawn AFTER UPDATE OR DELETE ON enterprise_identities
        FOR EACH ROW EXECUTE FUNCTION revoke_old_identity_sessions()
    """)


def downgrade():
    op.execute("DROP TRIGGER verified_identity_withdrawn ON enterprise_identities")
    op.execute("DROP FUNCTION revoke_old_identity_sessions()")
    op.execute("DROP TRIGGER employee_access_withdrawn ON employees")
    op.execute("DROP FUNCTION advance_employee_auth_generation()")
    op.drop_column("employees", "auth_generation")
