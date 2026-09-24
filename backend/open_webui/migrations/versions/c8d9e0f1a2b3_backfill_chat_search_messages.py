"""Backfill lightweight normalized messages used by conversation search.

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-09-24
"""

import json
import time

from alembic import op
import sqlalchemy as sa


revision = "c8d9e0f1a2b3"
down_revision = "b7c8d9e0f1a2"
branch_labels = None
depends_on = None

BATCH_SIZE = 1000


def _searchable_content(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            part.get("text")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        return "\n".join(parts) or None
    return None


def _timestamp(value, fallback):
    try:
        timestamp = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return fallback
    return timestamp // 1000 if timestamp > 10_000_000_000 else timestamp


def _upgrade_postgresql(bind) -> None:
    bind.execute(sa.text("""
        INSERT INTO chat_message (
            id, chat_id, user_id, role, parent_id, content, output, model_id,
            files, sources, embeds, done, status_history, error, usage,
            created_at, updated_at
        )
        SELECT
            c.id || '-' || message.key,
            c.id,
            c.user_id,
            COALESCE(NULLIF(message.value->>'role', ''), 'user'),
            COALESCE(message.value->>'parent_id', message.value->>'parentId'),
            CASE json_typeof(message.value->'content')
                WHEN 'string' THEN message.value->'content'
                WHEN 'array' THEN to_json((
                    SELECT string_agg(part->>'text', E'\n')
                    FROM json_array_elements(message.value->'content') AS part
                    WHERE json_typeof(part) = 'object' AND part->>'text' IS NOT NULL
                ))
                ELSE NULL
            END,
            NULL,
            COALESCE(message.value->>'model_id', message.value->>'model'),
            NULL,
            NULL,
            NULL,
            CASE
                WHEN lower(message.value->>'done') IN ('true', 'false')
                    THEN (message.value->>'done')::boolean
                ELSE true
            END,
            NULL,
            NULL,
            COALESCE(message.value->'usage', message.value#>'{info,usage}'),
            CASE
                WHEN COALESCE(message.value->>'timestamp', '') ~ '^[0-9]+([.][0-9]+)?$'
                THEN CASE
                    WHEN (message.value->>'timestamp')::numeric > 10000000000
                        THEN ((message.value->>'timestamp')::numeric / 1000)::bigint
                    ELSE (message.value->>'timestamp')::numeric::bigint
                END
                ELSE c.created_at
            END,
            c.updated_at
        FROM chat AS c
        CROSS JOIN LATERAL json_each(
            COALESCE(c.chat#>'{history,messages}', '{}'::json)
        ) AS message
        WHERE c.user_id NOT LIKE 'shared-%'
          AND (
              COALESCE(message.value->>'role', '') <> ''
              OR message.value->'content' IS NOT NULL
          )
          AND NOT EXISTS (
              SELECT 1 FROM chat_message AS indexed
              WHERE indexed.id = c.id || '-' || message.key
          )
        ON CONFLICT (id) DO NOTHING
    """))


def _upgrade_other(bind) -> None:
    chat = sa.table(
        "chat",
        sa.column("id", sa.Text()),
        sa.column("user_id", sa.Text()),
        sa.column("chat", sa.JSON()),
        sa.column("created_at", sa.BigInteger()),
        sa.column("updated_at", sa.BigInteger()),
    )
    message = sa.table(
        "chat_message",
        sa.column("id", sa.Text()),
        sa.column("chat_id", sa.Text()),
        sa.column("user_id", sa.Text()),
        sa.column("role", sa.Text()),
        sa.column("parent_id", sa.Text()),
        sa.column("content", sa.JSON()),
        sa.column("output", sa.JSON()),
        sa.column("model_id", sa.Text()),
        sa.column("files", sa.JSON()),
        sa.column("sources", sa.JSON()),
        sa.column("embeds", sa.JSON()),
        sa.column("done", sa.Boolean()),
        sa.column("status_history", sa.JSON()),
        sa.column("error", sa.JSON()),
        sa.column("usage", sa.JSON()),
        sa.column("created_at", sa.BigInteger()),
        sa.column("updated_at", sa.BigInteger()),
    )

    batch = []
    rows = bind.execution_options(stream_results=True).execute(
        sa.select(
            chat.c.id,
            chat.c.user_id,
            chat.c.chat,
            chat.c.created_at,
            chat.c.updated_at,
        ).where(~chat.c.user_id.like("shared-%"))
    )
    now = int(time.time())
    for row in rows:
        payload = row.chat
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError):
                continue
        history = payload.get("history") if isinstance(payload, dict) else None
        messages = history.get("messages") if isinstance(history, dict) else None
        if not isinstance(messages, dict):
            continue
        for message_id, data in messages.items():
            if not isinstance(data, dict) or not (
                data.get("role") or "content" in data
            ):
                continue
            info = data.get("info") if isinstance(data.get("info"), dict) else {}
            batch.append({
                "id": f"{row.id}-{message_id}",
                "chat_id": row.id,
                "user_id": row.user_id,
                "role": data.get("role") or "user",
                "parent_id": data.get("parent_id") or data.get("parentId"),
                "content": _searchable_content(data.get("content")),
                "output": None,
                "model_id": data.get("model_id") or data.get("model"),
                "files": None,
                "sources": None,
                "embeds": None,
                "done": data.get("done", True),
                "status_history": None,
                "error": None,
                "usage": data.get("usage") or info.get("usage"),
                "created_at": _timestamp(
                    data.get("timestamp"), row.created_at or now
                ),
                "updated_at": row.updated_at or now,
            })
            if len(batch) >= BATCH_SIZE:
                bind.execute(message.insert().prefix_with("OR IGNORE"), batch)
                batch.clear()
    if batch:
        bind.execute(message.insert().prefix_with("OR IGNORE"), batch)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        _upgrade_postgresql(bind)
    else:
        _upgrade_other(bind)
    op.create_index(
        "chat_message_chat_user_idx", "chat_message", ["chat_id", "user_id"]
    )


def downgrade() -> None:
    # Backfilled rows are valid normalized messages and remain useful after downgrade.
    op.drop_index("chat_message_chat_user_idx", table_name="chat_message")
