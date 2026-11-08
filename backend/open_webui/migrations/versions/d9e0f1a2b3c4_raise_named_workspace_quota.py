"""Raise the named-workspace allowance to four GiB.

Revision ID: d9e0f1a2b3c4
Revises: c8d9e0f1a2b3
"""

from alembic import op
import sqlalchemy as sa

revision = "d9e0f1a2b3c4"
down_revision = "c8d9e0f1a2b3"
branch_labels = None
depends_on = None

OLD_QUOTA = 2 * 1024**3
NEW_QUOTA = 4 * 1024**3


def upgrade() -> None:
    connection = op.get_bind()
    tables = set(sa.inspect(connection).get_table_names())
    for name in ("project", "agent_workspace"):
        if name in tables:
            table = sa.table(name, sa.column("quota_bytes", sa.BigInteger()))
            connection.execute(table.update().where(table.c.quota_bytes == OLD_QUOTA).values(quota_bytes=NEW_QUOTA))
    if "project" in tables:
        with op.batch_alter_table("project") as batch:
            batch.alter_column("quota_bytes", existing_type=sa.BigInteger(), existing_nullable=False, server_default=str(NEW_QUOTA))


def downgrade() -> None:
    # Existing allowances cannot be distinguished from explicitly saved values.
    # Restore only the insertion default; do not revoke allocated storage.
    if "project" in sa.inspect(op.get_bind()).get_table_names():
        with op.batch_alter_table("project") as batch:
            batch.alter_column("quota_bytes", existing_type=sa.BigInteger(), existing_nullable=False, server_default=str(OLD_QUOTA))
