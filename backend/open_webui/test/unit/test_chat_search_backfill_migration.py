from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa


def test_search_backfill_is_lightweight_and_idempotent():
    migration = import_module(
        "open_webui.migrations.versions.c8d9e0f1a2b3_backfill_chat_search_messages"
    )
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    chat = sa.Table(
        "chat",
        metadata,
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("chat", sa.JSON()),
        sa.Column("created_at", sa.BigInteger()),
        sa.Column("updated_at", sa.BigInteger()),
    )
    message = sa.Table(
        "chat_message",
        metadata,
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("chat_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text()),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("parent_id", sa.Text()),
        sa.Column("content", sa.JSON()),
        sa.Column("output", sa.JSON()),
        sa.Column("model_id", sa.Text()),
        sa.Column("files", sa.JSON()),
        sa.Column("sources", sa.JSON()),
        sa.Column("embeds", sa.JSON()),
        sa.Column("done", sa.Boolean()),
        sa.Column("status_history", sa.JSON()),
        sa.Column("error", sa.JSON()),
        sa.Column("usage", sa.JSON()),
        sa.Column("created_at", sa.BigInteger()),
        sa.Column("updated_at", sa.BigInteger()),
    )
    metadata.create_all(engine)

    payload = {
        "history": {
            "messages": {
                "existing": {"role": "user", "content": "legacy text"},
                "blocks": {
                    "role": "assistant",
                    "parentId": "existing",
                    "content": [
                        {"type": "text", "text": "visible text"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,private"},
                        },
                    ],
                    "info": {"usage": {"input_tokens": 2}},
                },
            }
        }
    }
    with engine.begin() as connection:
        connection.execute(chat.insert(), [
            {"id": "chat", "user_id": "owner", "chat": payload, "created_at": 1, "updated_at": 2},
            {"id": "shared", "user_id": "shared-chat", "chat": payload, "created_at": 1, "updated_at": 2},
        ])
        connection.execute(message.insert(), {
            "id": "chat-existing",
            "chat_id": "chat",
            "user_id": "owner",
            "role": "user",
            "content": "current text",
            "done": True,
            "created_at": 1,
            "updated_at": 1,
        })
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        migration._upgrade_other(connection)

        rows = {
            row.id: row
            for row in connection.execute(sa.select(message)).mappings()
        }
        assert set(rows) == {"chat-existing", "chat-blocks"}
        assert rows["chat-existing"]["content"] == "current text"
        assert rows["chat-blocks"]["content"] == "visible text"
        assert rows["chat-blocks"]["parent_id"] == "existing"
        assert rows["chat-blocks"]["usage"] == {"input_tokens": 2}
