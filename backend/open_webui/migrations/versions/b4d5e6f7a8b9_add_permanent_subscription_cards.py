"""Add permanent reset cards and durable admin operation receipts.

Revision ID: b4d5e6f7a8b9
Revises: a2b3c4d5e6f7

Existing credit.reset_cards values remain periodic. No balance is copied,
relabeled or cleared; the independent permanent balance starts at zero.
"""

from alembic import op
import sqlalchemy as sa

revision = "b4d5e6f7a8b9"
down_revision = "a2b3c4d5e6f7"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "credit" in tables and "permanent_reset_cards" not in {
        column["name"] for column in inspector.get_columns("credit")
    }:
        with op.batch_alter_table("credit") as batch:
            batch.add_column(sa.Column(
                "permanent_reset_cards", sa.Integer(), nullable=False, server_default="0"
            ))
    if "subscription_admin_operation" not in tables:
        op.create_table(
            "subscription_admin_operation",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("request_id", sa.String(), nullable=False),
            sa.Column("fingerprint", sa.String(), nullable=False),
            sa.Column("result", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.UniqueConstraint("user_id", "request_id", name="uq_subscription_admin_operation"),
        )


def downgrade():
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "subscription_admin_operation" in tables:
        op.drop_table("subscription_admin_operation")
    if "credit" in tables and "permanent_reset_cards" in {
        column["name"] for column in inspector.get_columns("credit")
    }:
        with op.batch_alter_table("credit") as batch:
            batch.drop_column("permanent_reset_cards")
