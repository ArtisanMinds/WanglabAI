"""Allow a group archive to publish without a personal submitter."""

import sqlalchemy as sa
from alembic import op

revision = "71f86e4d2c35"
down_revision = "0223913862db"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("library_group_share") as batch:
        batch.alter_column("user_id", existing_type=sa.String(), nullable=True)
    with op.batch_alter_table("library_group_notification") as batch:
        batch.alter_column("actor_id", existing_type=sa.String(), nullable=True)


def downgrade():
    connection = op.get_bind()
    for table, name in (("library_group_share", "user_id"), ("library_group_notification", "actor_id")):
        column = sa.column(name, sa.String())
        if connection.execute(sa.select(sa.literal(1)).select_from(sa.table(table, column))
                              .where(column.is_(None)).limit(1)).scalar() is not None:
            raise RuntimeError("Cannot downgrade while group archives have no personal submitter")
    with op.batch_alter_table("library_group_notification") as batch:
        batch.alter_column("actor_id", existing_type=sa.String(), nullable=False)
    with op.batch_alter_table("library_group_share") as batch:
        batch.alter_column("user_id", existing_type=sa.String(), nullable=False)
