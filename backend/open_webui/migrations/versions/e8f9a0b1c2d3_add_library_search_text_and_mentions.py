"""Add Library paper search text and research-group notifications.

Revision ID: e8f9a0b1c2d3
Revises: d7e8f9a0b1c2

Additive: one nullable column (backfilled from titles) and one new table.
"""

from alembic import op
import sqlalchemy as sa

revision = "e8f9a0b1c2d3"
down_revision = "d7e8f9a0b1c2"
branch_labels = None
depends_on = None


def _notification(metadata):
    table = sa.Table(
        "library_group_notification", metadata,
        sa.Column("id", sa.String(), primary_key=True), sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("group_id", sa.String(), nullable=False), sa.Column("kind", sa.String(), nullable=False),
        sa.Column("actor_id", sa.String(), nullable=False), sa.Column("share_id", sa.String(), nullable=True),
        sa.Column("comment_id", sa.String(), nullable=True), sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("read_at", sa.BigInteger(), nullable=True))
    sa.Index("ix_library_group_notification_user", table.c.user_id, table.c.read_at, table.c.created_at)
    return table


def upgrade():
    bind = op.get_bind()
    if "search_text" not in {column["name"] for column in sa.inspect(bind).get_columns("library_paper")}:
        op.add_column("library_paper", sa.Column("search_text", sa.Text(), nullable=True))
        op.execute("UPDATE library_paper SET search_text = lower(title)")
    _notification(sa.MetaData()).create(bind, checkfirst=True)


def downgrade():
    _notification(sa.MetaData()).drop(op.get_bind(), checkfirst=True)
    with op.batch_alter_table("library_paper") as batch:
        batch.drop_column("search_text")
