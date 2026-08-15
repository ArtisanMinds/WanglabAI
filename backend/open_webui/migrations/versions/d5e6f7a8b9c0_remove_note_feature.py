"""Remove note feature storage

Revision ID: d5e6f7a8b9c0
Revises: f0bd01a18a3d
Create Date: 2026-08-14 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from open_webui.migrations.util import get_existing_tables


revision: str = "d5e6f7a8b9c0"
down_revision: Union[str, None] = "f0bd01a18a3d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing_tables = set(get_existing_tables())
    connection = op.get_bind()

    if "access_grant" in existing_tables:
        connection.execute(
            sa.text("DELETE FROM access_grant WHERE resource_type = :resource_type"),
            {"resource_type": "note"},
        )

    if "note" in existing_tables:
        op.drop_table("note")


def downgrade() -> None:
    existing_tables = set(get_existing_tables())
    if "note" not in existing_tables:
        op.create_table(
            "note",
            sa.Column("id", sa.Text(), nullable=False, primary_key=True, unique=True),
            sa.Column("user_id", sa.Text(), nullable=True),
            sa.Column("title", sa.Text(), nullable=True),
            sa.Column("data", sa.JSON(), nullable=True),
            sa.Column("meta", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.BigInteger(), nullable=True),
            sa.Column("updated_at", sa.BigInteger(), nullable=True),
        )
