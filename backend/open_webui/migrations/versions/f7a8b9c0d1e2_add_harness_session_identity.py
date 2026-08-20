"""Decouple Harness sessions from saved chats.

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-08-17 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from open_webui.migrations.util import get_existing_tables

revision: str = "f7a8b9c0d1e2"
down_revision: Union[str, None] = "e6f7a8b9c0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _deduplicate_provider_jobs(connection) -> None:
    agent_job = sa.table(
        "agent_job",
        sa.column("id", sa.String()),
        sa.column("session_id", sa.String()),
        sa.column("parent_job_id", sa.String()),
        sa.column("provider_job_id", sa.String()),
        sa.column("updated_at", sa.BigInteger()),
    )
    rows = connection.execute(
        sa.select(
            agent_job.c.id,
            agent_job.c.session_id,
            agent_job.c.provider_job_id,
            agent_job.c.updated_at,
        )
        .where(agent_job.c.provider_job_id.is_not(None))
        .order_by(
            agent_job.c.session_id,
            agent_job.c.provider_job_id,
            agent_job.c.updated_at.desc(),
            agent_job.c.id.desc(),
        )
    )

    keepers: dict[tuple[str, str], str] = {}
    duplicates: dict[str, str] = {}
    for row in rows:
        key = (row.session_id, row.provider_job_id)
        keeper_id = keepers.setdefault(key, row.id)
        if keeper_id != row.id:
            duplicates[row.id] = keeper_id

    for duplicate_id, keeper_id in duplicates.items():
        connection.execute(
            agent_job.update()
            .where(agent_job.c.parent_job_id == duplicate_id)
            .values(parent_job_id=keeper_id)
        )
        connection.execute(agent_job.delete().where(agent_job.c.id == duplicate_id))


def upgrade() -> None:
    existing = set(get_existing_tables())
    if "agent_session" not in existing:
        return

    op.add_column(
        "agent_session",
        sa.Column("harness_session_id", sa.String(), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE agent_session "
            "SET harness_session_id = chat_id "
            "WHERE harness_session_id IS NULL"
        )
    )
    with op.batch_alter_table("agent_session") as batch:
        batch.alter_column("chat_id", existing_type=sa.String(), nullable=True)
        batch.alter_column(
            "harness_session_id", existing_type=sa.String(), nullable=False
        )
        batch.create_unique_constraint(
            "uq_agent_session_user_harness",
            ["user_id", "harness_session_id"],
        )
        batch.create_index(
            "ix_agent_session_harness_session_id",
            ["harness_session_id"],
            unique=False,
        )

    if "agent_run" in existing:
        op.add_column(
            "agent_run",
            sa.Column("harness_session_id", sa.String(), nullable=True),
        )
        op.execute(
            sa.text(
                "UPDATE agent_run "
                "SET harness_session_id = ("
                "SELECT agent_session.harness_session_id "
                "FROM agent_session "
                "WHERE agent_session.id = agent_run.session_id"
                ") WHERE harness_session_id IS NULL"
            )
        )
        with op.batch_alter_table("agent_run") as batch:
            batch.alter_column("chat_id", existing_type=sa.String(), nullable=True)
            batch.alter_column(
                "harness_session_id", existing_type=sa.String(), nullable=False
            )
            batch.create_index(
                "ix_agent_run_harness_session_id",
                ["harness_session_id"],
                unique=False,
            )

    if "agent_event" in existing:
        with op.batch_alter_table("agent_event") as batch:
            batch.alter_column("chat_id", existing_type=sa.String(), nullable=True)

    if "agent_job" in existing:
        _deduplicate_provider_jobs(op.get_bind())
        with op.batch_alter_table("agent_job") as batch:
            batch.create_unique_constraint(
                "uq_agent_job_session_provider",
                ["session_id", "provider_job_id"],
            )
            batch.create_index(
                "ix_agent_job_session_updated",
                ["session_id", "updated_at"],
                unique=False,
            )


def downgrade() -> None:
    existing = set(get_existing_tables())
    if "agent_session" not in existing:
        return

    # API-only sessions have no saved Chat row and cannot exist in the old schema.
    op.execute(sa.text("DELETE FROM agent_session WHERE chat_id IS NULL"))

    if "agent_job" in existing:
        with op.batch_alter_table("agent_job") as batch:
            batch.drop_index("ix_agent_job_session_updated")
            batch.drop_constraint("uq_agent_job_session_provider", type_="unique")

    if "agent_event" in existing:
        with op.batch_alter_table("agent_event") as batch:
            batch.alter_column("chat_id", existing_type=sa.String(), nullable=False)

    if "agent_run" in existing:
        with op.batch_alter_table("agent_run") as batch:
            batch.drop_index("ix_agent_run_harness_session_id")
            batch.drop_column("harness_session_id")
            batch.alter_column("chat_id", existing_type=sa.String(), nullable=False)

    with op.batch_alter_table("agent_session") as batch:
        batch.drop_index("ix_agent_session_harness_session_id")
        batch.drop_constraint("uq_agent_session_user_harness", type_="unique")
        batch.drop_column("harness_session_id")
        batch.alter_column("chat_id", existing_type=sa.String(), nullable=False)
