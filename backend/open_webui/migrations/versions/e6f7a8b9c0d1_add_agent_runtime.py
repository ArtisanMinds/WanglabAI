"""Add the durable Wanglab agent runtime.

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-08-16 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from open_webui.migrations.util import get_existing_tables

revision: str = "e6f7a8b9c0d1"
down_revision: Union[str, None] = "d5e6f7a8b9c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = set(get_existing_tables())

    if "agent_workspace" not in existing:
        op.create_table(
            "agent_workspace",
            sa.Column("id", sa.String(), nullable=False, primary_key=True),
            sa.Column("user_id", sa.String(), nullable=False, unique=True),
            sa.Column("terminal_id", sa.String(), nullable=True),
            sa.Column("policy_id", sa.String(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("project_id", sa.BigInteger(), nullable=True),
            sa.Column("quota_bytes", sa.BigInteger(), nullable=False),
            sa.Column("used_bytes", sa.BigInteger(), nullable=False),
            sa.Column("cpu_limit", sa.String(), nullable=False),
            sa.Column("memory_limit", sa.String(), nullable=False),
            sa.Column("data", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
        )
        op.create_index("ix_agent_workspace_user_id", "agent_workspace", ["user_id"])

    if "agent_session" not in existing:
        op.create_table(
            "agent_session",
            sa.Column("id", sa.String(), nullable=False, primary_key=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column(
                "chat_id",
                sa.String(),
                sa.ForeignKey("chat.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "workspace_id",
                sa.String(),
                sa.ForeignKey("agent_workspace.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("model_id", sa.String(), nullable=True),
            sa.Column("protocol", sa.String(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("current_run_id", sa.String(), nullable=True),
            sa.Column("last_event_seq", sa.BigInteger(), nullable=False),
            sa.Column("context_state", sa.JSON(), nullable=False),
            sa.Column("context_version", sa.BigInteger(), nullable=False),
            sa.Column("context_source_seq", sa.BigInteger(), nullable=False),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
            sa.UniqueConstraint(
                "user_id", "chat_id", name="uq_agent_session_user_chat"
            ),
        )
        op.create_index("ix_agent_session_user_id", "agent_session", ["user_id"])
        op.create_index("ix_agent_session_chat_id", "agent_session", ["chat_id"])
        op.create_index(
            "ix_agent_session_user_updated",
            "agent_session",
            ["user_id", "updated_at"],
        )

    if "agent_run" not in existing:
        op.create_table(
            "agent_run",
            sa.Column("id", sa.String(), nullable=False, primary_key=True),
            sa.Column(
                "session_id",
                sa.String(),
                sa.ForeignKey("agent_session.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("chat_id", sa.String(), nullable=False),
            sa.Column("message_id", sa.String(), nullable=False),
            sa.Column("parent_run_id", sa.String(), nullable=True),
            sa.Column("model_id", sa.String(), nullable=False),
            sa.Column("protocol", sa.String(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("task_id", sa.String(), nullable=False, unique=True),
            sa.Column("current_turn", sa.BigInteger(), nullable=False),
            sa.Column("current_step", sa.BigInteger(), nullable=False),
            sa.Column("cancel_requested", sa.Boolean(), nullable=False),
            sa.Column("lease_owner", sa.String(), nullable=True),
            sa.Column(
                "lease_generation", sa.BigInteger(), nullable=False, server_default="0"
            ),
            sa.Column("lease_expires_at", sa.BigInteger(), nullable=True),
            sa.Column("request_payload", sa.Text(), nullable=False),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("error", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.Column("started_at", sa.BigInteger(), nullable=True),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
            sa.Column("finished_at", sa.BigInteger(), nullable=True),
            sa.ForeignKeyConstraint(
                ["parent_run_id"], ["agent_run.id"], ondelete="SET NULL"
            ),
            sa.UniqueConstraint(
                "user_id", "message_id", name="uq_agent_run_user_message"
            ),
        )
        op.create_index("ix_agent_run_session_id", "agent_run", ["session_id"])
        op.create_index("ix_agent_run_user_id", "agent_run", ["user_id"])
        op.create_index("ix_agent_run_chat_id", "agent_run", ["chat_id"])
        op.create_index("ix_agent_run_message_id", "agent_run", ["message_id"])
        op.create_index("ix_agent_run_task_id", "agent_run", ["task_id"])
        op.create_index(
            "ix_agent_run_session_created", "agent_run", ["session_id", "created_at"]
        )
        op.create_index("ix_agent_run_user_status", "agent_run", ["user_id", "status"])
        op.create_index(
            "ix_agent_run_status_lease",
            "agent_run",
            ["status", "lease_expires_at"],
        )

    if "agent_event" not in existing:
        op.create_table(
            "agent_event",
            sa.Column("id", sa.String(), nullable=False, primary_key=True),
            sa.Column(
                "session_id",
                sa.String(),
                sa.ForeignKey("agent_session.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "run_id",
                sa.String(),
                sa.ForeignKey("agent_run.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("chat_id", sa.String(), nullable=False),
            sa.Column("message_id", sa.String(), nullable=True),
            sa.Column("seq", sa.BigInteger(), nullable=False),
            sa.Column("version", sa.BigInteger(), nullable=False),
            sa.Column("type", sa.String(), nullable=False),
            sa.Column("turn", sa.BigInteger(), nullable=True),
            sa.Column("step", sa.BigInteger(), nullable=True),
            sa.Column("dedupe_key", sa.String(), nullable=True),
            sa.Column("data", sa.JSON(), nullable=False),
            sa.Column("replay_state", sa.Text(), nullable=True),
            sa.Column("source_event_seqs", sa.JSON(), nullable=False),
            sa.Column("surface_op", sa.String(), nullable=True),
            sa.Column("ignorable", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.UniqueConstraint("session_id", "seq", name="uq_agent_event_session_seq"),
            sa.UniqueConstraint(
                "run_id", "dedupe_key", name="uq_agent_event_run_dedupe"
            ),
        )
        op.create_index(
            "ix_agent_event_session_seq", "agent_event", ["session_id", "seq"]
        )
        op.create_index("ix_agent_event_run_seq", "agent_event", ["run_id", "seq"])
        op.create_index(
            "ix_agent_event_chat_created", "agent_event", ["chat_id", "created_at"]
        )

    if "agent_projection" not in existing:
        op.create_table(
            "agent_projection",
            sa.Column("session_id", sa.String(), nullable=False, primary_key=True),
            sa.Column("key", sa.String(), nullable=False, primary_key=True),
            sa.Column("state", sa.JSON(), nullable=False),
            sa.Column("state_version", sa.BigInteger(), nullable=False),
            sa.Column("event_seq", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
            sa.ForeignKeyConstraint(
                ["session_id"], ["agent_session.id"], ondelete="CASCADE"
            ),
        )
        op.create_index(
            "ix_agent_projection_key_updated",
            "agent_projection",
            ["key", "updated_at"],
        )

    if "agent_usage" not in existing:
        op.create_table(
            "agent_usage",
            sa.Column("id", sa.String(), nullable=False, primary_key=True),
            sa.Column(
                "run_id",
                sa.String(),
                sa.ForeignKey("agent_run.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("provider", sa.String(), nullable=False),
            sa.Column("provider_response_id", sa.String(), nullable=True),
            sa.Column("step_key", sa.String(), nullable=False),
            sa.Column("idempotency_key", sa.String(), nullable=False),
            sa.Column("uncached_input_tokens", sa.BigInteger(), nullable=False),
            sa.Column("cache_read_tokens", sa.BigInteger(), nullable=False),
            sa.Column("cache_write_tokens", sa.BigInteger(), nullable=False),
            sa.Column("output_tokens", sa.BigInteger(), nullable=False),
            sa.Column("reasoning_tokens", sa.BigInteger(), nullable=False),
            sa.Column("total_tokens", sa.BigInteger(), nullable=False),
            sa.Column("cost", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.UniqueConstraint(
                "run_id", "idempotency_key", name="uq_agent_usage_run_idempotency"
            ),
        )
        op.create_index(
            "ix_agent_usage_user_created", "agent_usage", ["user_id", "created_at"]
        )
        op.create_index(
            "ix_agent_usage_provider_response",
            "agent_usage",
            ["provider", "provider_response_id"],
        )
    else:
        usage_columns = {
            column["name"]
            for column in sa.inspect(op.get_bind()).get_columns("agent_usage")
        }
        if "reasoning_tokens" not in usage_columns:
            op.add_column(
                "agent_usage",
                sa.Column(
                    "reasoning_tokens",
                    sa.BigInteger(),
                    nullable=False,
                    server_default="0",
                ),
            )

    if "agent_job" not in existing:
        op.create_table(
            "agent_job",
            sa.Column("id", sa.String(), nullable=False, primary_key=True),
            sa.Column(
                "session_id",
                sa.String(),
                sa.ForeignKey("agent_session.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "run_id",
                sa.String(),
                sa.ForeignKey("agent_run.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("parent_job_id", sa.String(), nullable=True),
            sa.Column("provider_job_id", sa.String(), nullable=True),
            sa.Column("idempotency_key", sa.String(), nullable=False),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("label", sa.Text(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("turn", sa.BigInteger(), nullable=True),
            sa.Column("step", sa.BigInteger(), nullable=True),
            sa.Column("progress", sa.BigInteger(), nullable=True),
            sa.Column("request", sa.JSON(), nullable=False),
            sa.Column("result", sa.JSON(), nullable=True),
            sa.Column("error", sa.JSON(), nullable=True),
            sa.Column("resource_limits", sa.JSON(), nullable=False),
            sa.Column("started_at", sa.BigInteger(), nullable=False),
            sa.Column("heartbeat_at", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
            sa.Column("finished_at", sa.BigInteger(), nullable=True),
            sa.ForeignKeyConstraint(
                ["parent_job_id"], ["agent_job.id"], ondelete="SET NULL"
            ),
            sa.UniqueConstraint(
                "run_id", "idempotency_key", name="uq_agent_job_run_idempotency"
            ),
        )
        op.create_index("ix_agent_job_session_id", "agent_job", ["session_id"])
        op.create_index("ix_agent_job_run_id", "agent_job", ["run_id"])
        op.create_index("ix_agent_job_user_id", "agent_job", ["user_id"])
        op.create_index(
            "ix_agent_job_user_updated", "agent_job", ["user_id", "updated_at"]
        )
        op.create_index(
            "ix_agent_job_status_heartbeat",
            "agent_job",
            ["status", "heartbeat_at"],
        )


def downgrade() -> None:
    existing = set(get_existing_tables())
    for table in (
        "agent_job",
        "agent_usage",
        "agent_projection",
        "agent_event",
        "agent_run",
        "agent_session",
        "agent_workspace",
    ):
        if table in existing:
            op.drop_table(table)
