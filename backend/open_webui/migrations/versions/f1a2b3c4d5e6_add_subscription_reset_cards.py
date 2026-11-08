"""Add subscription reset cards and a per-user ledger time index.

Revision ID: f1a2b3c4d5e6
Revises: e0f1a2b3c4d5

* ``credit.reset_cards``: cards the user holds now. Every card expires with
  the current subscription period: each period start sets the counter to
  ``reset_cards_per_period`` (replace, not add); admins add to it.
* ``user_subscription.reset_cards_per_period``: cards per period (0 = none).
* ``user_subscription.reset_cards_granted_at``: period start whose counter
  was set; the claim keeps the period-start replace idempotent across workers.
* ``ix_credit_log_user_created_at``: bounds the per-cycle usage aggregation.

Every existing row gets 0. The upgrade is idempotent and runs on PostgreSQL
and SQLite.
"""

from alembic import op
import sqlalchemy as sa

from open_webui.migrations.util import get_existing_tables

revision = "f1a2b3c4d5e6"
down_revision = "e0f1a2b3c4d5"
branch_labels = None
depends_on = None

LEDGER_INDEX = "ix_credit_log_user_created_at"


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index.get("name") for index in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    tables = set(get_existing_tables())

    if "credit" in tables and "reset_cards" not in _columns("credit"):
        with op.batch_alter_table("credit") as batch:
            batch.add_column(
                sa.Column("reset_cards", sa.Integer(), nullable=False, server_default="0")
            )

    if "user_subscription" in tables:
        columns = _columns("user_subscription")
        with op.batch_alter_table("user_subscription") as batch:
            if "reset_cards_per_period" not in columns:
                batch.add_column(
                    sa.Column(
                        "reset_cards_per_period", sa.Integer(), nullable=False, server_default="0"
                    )
                )
            if "reset_cards_granted_at" not in columns:
                batch.add_column(sa.Column("reset_cards_granted_at", sa.BigInteger(), nullable=True))

    if "credit_log" in tables and LEDGER_INDEX not in _indexes("credit_log"):
        op.create_index(LEDGER_INDEX, "credit_log", ["user_id", "created_at"], unique=False)


def downgrade() -> None:
    tables = set(get_existing_tables())

    if "credit_log" in tables and LEDGER_INDEX in _indexes("credit_log"):
        op.drop_index(LEDGER_INDEX, table_name="credit_log")

    if "user_subscription" in tables:
        columns = _columns("user_subscription")
        with op.batch_alter_table("user_subscription") as batch:
            if "reset_cards_granted_at" in columns:
                batch.drop_column("reset_cards_granted_at")
            if "reset_cards_per_period" in columns:
                batch.drop_column("reset_cards_per_period")

    if "credit" in tables and "reset_cards" in _columns("credit"):
        with op.batch_alter_table("credit") as batch:
            batch.drop_column("reset_cards")
