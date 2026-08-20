"""Add durable idempotency keys to credit settlements.

Revision ID: c1d2e3f4a5b6
Revises: b0c1d2e3f4a5
Create Date: 2026-08-18 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from open_webui.migrations.util import get_existing_tables

revision: str = "c1d2e3f4a5b6"
down_revision: Union[str, None] = "b0c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "credit_log" not in set(get_existing_tables()):
        return
    columns = {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("credit_log")
    }
    constraints = {
        constraint.get("name")
        for constraint in sa.inspect(op.get_bind()).get_unique_constraints("credit_log")
    }
    with op.batch_alter_table("credit_log") as batch:
        if "idempotency_key" not in columns:
            batch.add_column(sa.Column("idempotency_key", sa.String(), nullable=True))
        if "uq_credit_log_user_idempotency" not in constraints:
            batch.create_unique_constraint(
                "uq_credit_log_user_idempotency",
                ["user_id", "idempotency_key"],
            )


def downgrade() -> None:
    if "credit_log" not in set(get_existing_tables()):
        return
    columns = {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("credit_log")
    }
    constraints = {
        constraint.get("name")
        for constraint in sa.inspect(op.get_bind()).get_unique_constraints("credit_log")
    }
    with op.batch_alter_table("credit_log") as batch:
        if "uq_credit_log_user_idempotency" in constraints:
            batch.drop_constraint("uq_credit_log_user_idempotency", type_="unique")
        if "idempotency_key" in columns:
            batch.drop_column("idempotency_key")
