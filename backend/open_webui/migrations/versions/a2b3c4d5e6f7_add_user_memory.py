"""Add per-user memory tables.

Revision ID: a2b3c4d5e6f7
Revises: f1a2b3c4d5e6

* ``user_memory``: one row per remembered item (automatic turn summary or
  manual entry), owner-scoped, with rating and recall statistics.
* ``user_memory_turn``: completed turns waiting for their single extraction.
* ``user_memory_recall``: which memories were injected into which prompt.
* ``user_memory_setting``: each user's opt-in switch (absent means off).

The legacy upstream ``memory`` table is left untouched. The upgrade is
idempotent and runs on PostgreSQL and SQLite.
"""

from alembic import op
import sqlalchemy as sa

revision = "a2b3c4d5e6f7"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


def _indexes(inspector, table):
    return {index["name"] for index in inspector.get_indexes(table)}


def upgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names())

    if "user_memory" not in tables:
        op.create_table(
            "user_memory",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("kind", sa.String(), nullable=False, server_default="auto"),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("outcome", sa.String(), nullable=True),
            sa.Column("triples", sa.JSON(), nullable=True),
            sa.Column("source_question", sa.Text(), nullable=True),
            sa.Column("source_answer", sa.Text(), nullable=True),
            sa.Column("source_chat_id", sa.String(), nullable=True),
            sa.Column("source_turn_id", sa.String(), nullable=True),
            sa.Column("rating", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("recall_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_recalled_at", sa.BigInteger(), nullable=True),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
            sa.UniqueConstraint("user_id", "source_turn_id", name="uq_user_memory_turn"),
        )
    if "user_memory_turn" not in tables:
        op.create_table(
            "user_memory_turn",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("chat_id", sa.String(), nullable=False),
            sa.Column("run_id", sa.String(), nullable=True),
            sa.Column("question", sa.Text(), nullable=False),
            sa.Column("answer", sa.Text(), nullable=False),
            sa.Column("status", sa.String(), nullable=False, server_default="pending"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("next_attempt_at", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("lease_until", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("memory_id", sa.String(), nullable=True),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
        )
    if "user_memory_recall" not in tables:
        op.create_table(
            "user_memory_recall",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("chat_id", sa.String(), nullable=False),
            sa.Column("request_id", sa.String(), nullable=True),
            sa.Column("memory_ids", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
        )
    if "user_memory_setting" not in tables:
        op.create_table(
            "user_memory_setting",
            sa.Column("user_id", sa.String(), primary_key=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
        )

    inspector = sa.inspect(connection)
    wanted = {
        "user_memory": (
            ("ix_user_memory_user_rating", ["user_id", "rating"]),
            ("ix_user_memory_source_chat", ["source_chat_id"]),
        ),
        "user_memory_turn": (
            ("ix_user_memory_turn_due", ["user_id", "status", "next_attempt_at"]),
            ("ix_user_memory_turn_chat", ["chat_id"]),
        ),
        "user_memory_recall": (("ix_user_memory_recall_chat", ["user_id", "chat_id"]),),
    }
    for table, indexes in wanted.items():
        existing = _indexes(inspector, table)
        for name, columns in indexes:
            if name not in existing:
                op.create_index(name, table, columns)


def downgrade() -> None:
    connection = op.get_bind()
    tables = set(sa.inspect(connection).get_table_names())
    for table in ("user_memory_setting", "user_memory_recall", "user_memory_turn", "user_memory"):
        if table in tables:
            op.drop_table(table)
