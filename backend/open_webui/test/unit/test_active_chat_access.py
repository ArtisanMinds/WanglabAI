import os
from unittest.mock import patch

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.chats import Chat, Chats


def _chat(chat_id: str, user_id: str) -> Chat:
    return Chat(
        id=chat_id,
        user_id=user_id,
        title=chat_id,
        chat={},
        created_at=1,
        updated_at=1,
    )


def test_existing_chat_ids_are_filtered_by_owner_without_loading_chat_json():
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)

    with Session(engine) as session:
        session.add_all(
            [
                _chat("own-chat", "user-1"),
                _chat("other-chat", "user-2"),
            ]
        )
        session.commit()

        with patch("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True):
            assert Chats.get_existing_chat_ids(
                ["own-chat", "other-chat", "missing-chat", "own-chat"],
                user_id="user-1",
                db=session,
            ) == ["own-chat"]


def test_existing_chat_ids_allow_cross_user_lookup_without_owner_filter():
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)

    with Session(engine) as session:
        session.add_all(
            [
                _chat("own-chat", "admin-1"),
                _chat("other-chat", "user-2"),
            ]
        )
        session.commit()

        with patch("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True):
            assert Chats.get_existing_chat_ids(
                ["other-chat", "missing-chat", "own-chat"],
                user_id=None,
                db=session,
            ) == ["other-chat", "own-chat"]
