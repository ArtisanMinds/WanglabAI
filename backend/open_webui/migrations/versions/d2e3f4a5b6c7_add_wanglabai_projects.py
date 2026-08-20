"""Add WanglabAI projects and chat bindings.

Revision ID: d2e3f4a5b6c7
Revises: c1d2e3f4a5b6
Create Date: 2026-08-19 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from open_webui.migrations.util import get_existing_tables

revision: str = "d2e3f4a5b6c7"
down_revision: Union[str, None] = "c1d2e3f4a5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


PROJECT_QUOTA_BYTES = 2 * 1024**3


def _columns(table_name: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table_name)}


def upgrade() -> None:
    existing = set(get_existing_tables())

    if "project" not in existing:
        op.create_table(
            "project",
            # SQLite only auto-increments an exact INTEGER PRIMARY KEY. Keep
            # local migration/test databases behaviorally identical to the
            # PostgreSQL BIGINT identity used by the candidate deployment.
            sa.Column(
                "id",
                sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("name", sa.Text(), nullable=False),
            sa.Column("slug", sa.Text(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("type", sa.Text(), nullable=False, server_default="workspace"),
            sa.Column("root_path", sa.Text(), nullable=True),
            sa.Column("default_profile", sa.Text(), nullable=True),
            sa.Column("terminal_context_id", sa.Text(), nullable=True),
            sa.Column(
                "quota_bytes",
                sa.BigInteger(),
                nullable=False,
                server_default=str(PROJECT_QUOTA_BYTES),
            ),
            sa.Column("meta", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
            sa.Column("deleted_at", sa.BigInteger(), nullable=True),
            sa.UniqueConstraint("user_id", "slug", name="uq_project_user_slug"),
        )
        op.create_index("ix_project_user_id", "project", ["user_id"])
        op.create_index("ix_project_user_updated", "project", ["user_id", "updated_at"])

    if "chat" in existing and "project_id" not in _columns("chat"):
        with op.batch_alter_table("chat") as batch:
            batch.add_column(sa.Column("project_id", sa.BigInteger(), nullable=True))
            batch.create_index("ix_chat_project_id", ["project_id"])

    if "agent_session" in existing and "project_id" not in _columns("agent_session"):
        with op.batch_alter_table("agent_session") as batch:
            batch.add_column(sa.Column("project_id", sa.BigInteger(), nullable=True))
            batch.create_index("ix_agent_session_project_id", ["project_id"])


def downgrade() -> None:
    existing = set(get_existing_tables())

    if "agent_session" in existing and "project_id" in _columns("agent_session"):
        with op.batch_alter_table("agent_session") as batch:
            batch.drop_index("ix_agent_session_project_id")
            batch.drop_column("project_id")

    if "chat" in existing and "project_id" in _columns("chat"):
        with op.batch_alter_table("chat") as batch:
            batch.drop_index("ix_chat_project_id")
            batch.drop_column("project_id")

    if "project" in existing:
        op.drop_index("ix_project_user_updated", table_name="project")
        op.drop_index("ix_project_user_id", table_name="project")
        op.drop_table("project")
