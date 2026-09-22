"""Project billing fields without reading full request payloads.

Revision ID: b7c8d9e0f1a2
Revises: a6b7c8d9e0f1
Create Date: 2026-09-23
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from open_webui.utils.credit.summary import credit_log_summary

revision = "b7c8d9e0f1a2"
down_revision = "a6b7c8d9e0f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column("credit_log", sa.Column(
        "summary", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=True,
    ))
    if bind.dialect.name == "postgresql":
        # Parse each historical receipt once; balances and original details stay intact.
        bind.execute(sa.text("""
            WITH parsed AS MATERIALIZED (
                SELECT id, detail::jsonb AS detail FROM credit_log
            )
            UPDATE credit_log AS ledger SET summary = jsonb_build_object(
                'desc', COALESCE(NULLIF(parsed.detail->'desc', 'null'::jsonb), '""'::jsonb),
                'api_params', jsonb_build_object('model', jsonb_strip_nulls(jsonb_build_object(
                    'id', parsed.detail#>'{api_params,model,id}',
                    'name', parsed.detail#>'{api_params,model,name}'
                ))),
                'usage', CASE WHEN jsonb_typeof(parsed.detail->'usage') = 'object'
                    THEN parsed.detail->'usage' ELSE '{}'::jsonb END
            ) FROM parsed WHERE ledger.id = parsed.id
        """))
    else:
        ledger = sa.table("credit_log", sa.column("id", sa.String()),
                          sa.column("detail", sa.JSON()), sa.column("summary", sa.JSON()))
        last_id = None
        while True:
            query = sa.select(ledger.c.id, ledger.c.detail).order_by(ledger.c.id).limit(500)
            if last_id is not None:
                query = query.where(ledger.c.id > last_id)
            rows = bind.execute(query).all()
            if not rows:
                break
            bind.execute(
                ledger.update().where(ledger.c.id == sa.bindparam("row_id"))
                .values(summary=sa.bindparam("row_summary")),
                [{"row_id": row.id, "row_summary": credit_log_summary(row.detail)} for row in rows],
            )
            last_id = rows[-1].id


def downgrade() -> None:
    op.drop_column("credit_log", "summary")
