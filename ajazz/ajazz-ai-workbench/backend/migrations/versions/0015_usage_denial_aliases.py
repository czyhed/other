"""Preserve witnessed denial request IDs on each archived usage row."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0015_usage_denial_aliases"
down_revision = "0014_usage_denial_links"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("usage_calls", sa.Column("denial_request_ids", postgresql.ARRAY(sa.Uuid())))
    op.execute("""
        CREATE FUNCTION public.usage_denial_witness(c public.usage_calls) RETURNS bytea
        LANGUAGE sql STABLE STRICT SET search_path = pg_catalog AS $$
            SELECT sha256(convert_to(jsonb_build_array(c.employee_id, c.department_id, c.model_id,
                c.error_category, c.status, c.request_id, extract(epoch FROM c.started_at))::text, 'UTF8'))
        $$
    """)
    # The 0014 witness was computed in PostgreSQL. Recompute against the exact
    # current row before trusting any old receipt, including after ledger key reuse.
    op.execute("""
        UPDATE usage_calls u SET denial_request_ids = links.ids FROM (
            SELECT c.enterprise_id, c.call_id,
                   array_agg(DISTINCT r.denial_request_id ORDER BY r.denial_request_id) AS ids
            FROM usage_calls c JOIN usage_projection_receipts r USING (enterprise_id, call_id)
            WHERE c.status = 'rejected' AND r.denial_request_id IS NOT NULL
              AND r.denial_request_id IS DISTINCT FROM c.request_id
              AND r.denial_witness = public.usage_denial_witness(c)
            GROUP BY c.enterprise_id, c.call_id
        ) links WHERE u.enterprise_id = links.enterprise_id AND u.call_id = links.call_id
    """)
    op.create_index("ix_usage_calls_denial_request_ids", "usage_calls", ["denial_request_ids"],
                    postgresql_using="gin")


def downgrade():
    op.drop_index("ix_usage_calls_denial_request_ids", table_name="usage_calls")
    op.execute("DROP FUNCTION public.usage_denial_witness(public.usage_calls)")
    op.drop_column("usage_calls", "denial_request_ids")
