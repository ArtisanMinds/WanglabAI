import os
from unittest.mock import patch

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat, Chats


def test_message_upsert_persists_legacy_json_and_normalized_row():
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    ChatMessage.__table__.create(engine)

    with Session(engine, expire_on_commit=False) as session:
        session.add(
            Chat(
                id="chat-1",
                user_id="user-1",
                title="Chat",
                chat={
                    "title": "Chat",
                    "history": {
                        "currentId": "message-1",
                        "messages": {
                            "message-1": {
                                "id": "message-1",
                                "role": "assistant",
                                "content": "old",
                            }
                        },
                    },
                },
                created_at=1,
                updated_at=1,
            )
        )
        session.commit()

        with patch("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True):
            result = Chats.upsert_message_to_chat_by_id_and_message_id(
                "chat-1",
                "message-1",
                {"content": "new", "done": True},
                db=session,
            )

        assert result is not None
        session.expire_all()
        stored_chat = session.get(Chat, "chat-1")
        stored_message = session.get(ChatMessage, "chat-1-message-1")

        assert stored_chat.chat["history"]["messages"]["message-1"]["content"] == "new"
        assert stored_message.content == "new"
        assert stored_message.done is True


def test_full_chat_update_syncs_normalized_messages_in_same_transaction():
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    ChatMessage.__table__.create(engine)

    with Session(engine, expire_on_commit=False) as session:
        session.add(
            Chat(
                id="chat-1",
                user_id="user-1",
                title="Chat",
                chat={"title": "Chat", "history": {"messages": {}}},
                created_at=1,
                updated_at=1,
            )
        )
        session.commit()
        payload = {
            "title": "Chat",
            "history": {
                "currentId": "assistant",
                "messages": {
                    "user": {
                        "id": "user",
                        "role": "user",
                        "content": "question",
                    },
                    "assistant": {
                        "id": "assistant",
                        "parentId": "user",
                        "role": "assistant",
                        "content": "answer",
                    },
                },
            },
        }

        with patch("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True):
            result = Chats.update_chat_by_id(
                "chat-1", payload, sync_messages=True, db=session
            )

        assert result is not None
        rows = session.query(ChatMessage).order_by(ChatMessage.id).all()
        assert [row.content for row in rows] == ["answer", "question"]
        assert rows[0].parent_id == "user"


def test_full_chat_update_rolls_back_when_message_sync_fails():
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    ChatMessage.__table__.create(engine)

    with Session(engine, expire_on_commit=False) as session:
        session.add(
            Chat(
                id="chat-1",
                user_id="user-1",
                title="Before",
                chat={"title": "Before", "history": {"messages": {}}},
                created_at=1,
                updated_at=1,
            )
        )
        session.commit()
        with patch("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True):
            with patch(
                "open_webui.models.chats.ChatMessages.upsert_messages",
                side_effect=RuntimeError("sync failed"),
            ):
                result = Chats.update_chat_by_id(
                    "chat-1",
                    {
                        "title": "After",
                        "history": {
                            "messages": {
                                "message": {
                                    "role": "user",
                                    "content": "new",
                                }
                            }
                        },
                    },
                    sync_messages=True,
                    db=session,
                )

        assert result is None
        session.expire_all()
        stored = session.get(Chat, "chat-1")
        assert stored.title == "Before"
        assert session.query(ChatMessage).count() == 0


def test_full_chat_update_does_not_rewrite_unchanged_history():
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    ChatMessage.__table__.create(engine)

    with Session(engine, expire_on_commit=False) as session:
        history = {
            "currentId": "assistant",
            "messages": {
                "user": {"role": "user", "content": "question"},
                "assistant": {
                    "role": "assistant",
                    "parentId": "user",
                    "content": "draft",
                },
            },
        }
        session.add(Chat(
            id="chat-1", user_id="user-1", title="Chat",
            chat={"title": "Chat", "history": history},
            created_at=1, updated_at=1,
        ))
        session.add_all([
            ChatMessage(
                id="chat-1-user", chat_id="chat-1", user_id="user-1",
                role="user", content="question", created_at=1, updated_at=10,
            ),
            ChatMessage(
                id="chat-1-assistant", chat_id="chat-1", user_id="user-1",
                role="assistant", parent_id="user", content="draft",
                created_at=2, updated_at=10,
            ),
        ])
        session.commit()
        history["messages"]["assistant"]["content"] = "final"

        with patch("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True):
            with patch("open_webui.models.chat_messages.time.time", return_value=20):
                result = Chats.update_chat_by_id(
                    "chat-1",
                    {"title": "Chat", "history": history},
                    sync_messages=True,
                    db=session,
                )

        assert result is not None
        session.expire_all()
        user_message = session.get(ChatMessage, "chat-1-user")
        assistant_message = session.get(ChatMessage, "chat-1-assistant")
        assert user_message.updated_at == 10
        assert assistant_message.updated_at == 20
        assert assistant_message.content == "final"
