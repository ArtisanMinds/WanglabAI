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
