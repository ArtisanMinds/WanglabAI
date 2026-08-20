"""Preserve raw provider usage and distinguish an absent token total.

Revision ID: a8b9c0d1e2f3
Revises: f7a8b9c0d1e2
Create Date: 2026-08-18 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from open_webui.migrations.util import get_existing_tables

revision: str = "a8b9c0d1e2f3"
down_revision: Union[str, None] = "f7a8b9c0d1e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "agent_usage" not in set(get_existing_tables()):
        return
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("agent_usage")
    }
    with op.batch_alter_table("agent_usage") as batch:
        if "provider_usage" not in columns:
            batch.add_column(
                sa.Column(
                    "provider_usage",
                    sa.JSON(),
                    nullable=False,
                    server_default=sa.text("'{}'"),
                )
            )
        batch.alter_column(
            "total_tokens",
            existing_type=sa.BigInteger(),
            nullable=True,
        )


def downgrade() -> None:
    if "agent_usage" not in set(get_existing_tables()):
        return
    op.execute(sa.text("UPDATE agent_usage SET total_tokens = 0 WHERE total_tokens IS NULL"))
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns("agent_usage")
    }
    with op.batch_alter_table("agent_usage") as batch:
        batch.alter_column(
            "total_tokens",
            existing_type=sa.BigInteger(),
            nullable=False,
        )
        if "provider_usage" in columns:
            batch.drop_column("provider_usage")
