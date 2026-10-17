from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat, ChatImportForm, ChatsImportForm
from open_webui.models.tags import Tag
from open_webui.routers import chats


@pytest.fixture
def import_database(monkeypatch):
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    ChatMessage.__table__.create(engine)
    Tag.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    with Session(engine) as db:
        yield db
    engine.dispose()


@pytest.mark.asyncio
async def test_imported_chats_register_tags_once_for_the_importing_user(import_database):
    db = import_database
    db.add_all([
        Tag(id="research", name="Research", user_id="owner", meta={"retained": True}),
        Tag(id="shared", name="Another user's tag", user_id="other"),
    ])
    db.commit()
    result = await chats.import_chats(
        ChatsImportForm(chats=[
            ChatImportForm(chat={"title": "First"}, meta={"tags": ["research", "shared"]}),
            ChatImportForm(chat={"title": "Second"}, meta={"tags": ["shared"]}),
        ]),
        user=SimpleNamespace(id="owner"), db=db,
    )

    assert len(result) == 2
    assert result[0].meta == {"tags": ["research", "shared"]}
    assert result[1].meta == {"tags": ["shared"]}
    assert all(chat.user_id == "owner" for chat in result)
    tags = {(tag.user_id, tag.id): tag for tag in db.scalars(select(Tag))}
    assert set(tags) == {("owner", "research"), ("owner", "shared"), ("other", "shared")}
    assert tags["owner", "research"].name == "Research"
    assert tags["owner", "research"].meta == {"retained": True}
    assert tags["other", "shared"].name == "Another user's tag"
    assert [tag.id for tag in await chats.get_all_user_tags(SimpleNamespace(id="owner"), db)] == ["research", "shared"]


@pytest.mark.asyncio
async def test_import_without_tags_keeps_metadata_and_creates_no_tag_rows(import_database):
    result = await chats.import_chats(
        ChatsImportForm(chats=[
            ChatImportForm(chat={"title": "No metadata"}),
            ChatImportForm(chat={"title": "Other metadata"}, meta={"custom": "retained"}),
            ChatImportForm(chat={"title": "Empty tags"}, meta={"tags": []}),
        ]),
        user=SimpleNamespace(id="owner"), db=import_database,
    )

    assert [chat.meta for chat in result] == [{}, {"custom": "retained"}, {"tags": []}]
    assert list(import_database.scalars(select(Tag))) == []
