"""Add subscription tables and user aliases/tags

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-03-17 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- user_subscription table ---
    op.create_table(
        "user_subscription",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("plan", sa.String(), nullable=False),
        sa.Column("starts_at", sa.BigInteger(), nullable=False),
        sa.Column("ends_at", sa.BigInteger(), nullable=False),
        sa.Column("timezone", sa.String(), nullable=False, server_default="Asia/Shanghai"),
        sa.Column("balance_reset_interval_days", sa.BigInteger(), nullable=True),
        sa.Column("balance_reset_anchor_at", sa.BigInteger(), nullable=True),
        sa.Column("balance_reset_credit", sa.Numeric(precision=24, scale=12), nullable=True),
        sa.Column("balance_reset_last_at", sa.BigInteger(), nullable=True),
        sa.Column("balance_reset_time_of_day", sa.BigInteger(), nullable=True),
        sa.Column("balance_reset_mode", sa.String(), nullable=True),
        sa.Column("daily_reset_credit", sa.Numeric(precision=24, scale=12), nullable=True),
        sa.Column("daily_reset_last_at", sa.BigInteger(), nullable=True),
        sa.Column("credit_cleared_at", sa.BigInteger(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_user_subscription_user_id", "user_subscription", ["user_id"], unique=True)

    # --- subscription_event table ---
    op.create_table(
        "subscription_event",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("admin_id", sa.String(), nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("old", sa.JSON(), nullable=True),
        sa.Column("new", sa.JSON(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_subscription_event_user_id", "subscription_event", ["user_id"])
    op.create_index("ix_subscription_event_admin_id", "subscription_event", ["admin_id"])
    op.create_index("ix_subscription_event_created_at", "subscription_event", ["created_at"])

    # --- user table: add aliases and user_tags ---
    op.add_column("user", sa.Column("aliases", sa.Text(), nullable=True))
    op.add_column("user", sa.Column("user_tags", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("user") as batch_op:
        batch_op.drop_column("user_tags")
        batch_op.drop_column("aliases")

    op.drop_table("subscription_event")
    op.drop_table("user_subscription")
