from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.internal.db import get_session
from open_webui.models import chats as chat_models
from open_webui.models.agents import AgentSession, AgentWorkspace
from open_webui.models.chats import Chat
from open_webui.routers import chats
from open_webui.utils.auth import get_verified_user


@pytest.fixture
def chat_history(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'history.db'}")
    for model in (Chat, AgentWorkspace, AgentSession):
        model.__table__.create(engine)

    @contextmanager
    def db_context(db=None):
        yield db

    monkeypatch.setattr(chat_models, "get_db_context", db_context)

    def db_session():
        with Session(engine) as db:
            yield db

    app = FastAPI()
    app.include_router(chats.router, prefix="/api/v1/chats")
    app.dependency_overrides[get_session] = db_session
    app.dependency_overrides[get_verified_user] = lambda: SimpleNamespace(id="owner")

    with TestClient(app) as client:
        yield client, engine
    engine.dispose()


def record(chat_id, updated_at, **values):
    return Chat(**{
        "id": chat_id, "user_id": "owner", "title": chat_id, "chat": {},
        "created_at": 1, "updated_at": updated_at, **values,
    })


def listed_ids(client, path="/", **params):
    response = client.get(f"/api/v1/chats{path}", params=params)
    assert response.status_code == 200, response.text
    return [chat["id"] for chat in response.json()]


def test_history_includes_the_owners_saved_folder_and_library_conversations(chat_history):
    client, engine = chat_history
    paper_chat = "draft-" + "1" * 32
    with Session(engine) as db:
        db.add_all([
            record("ordinary", 5),
            record("folder", 4, folder_id="folder-id"),
            record(paper_chat, 8, folder_id="library-folder", meta={"library": {"paper_id": "paper"}}),
            record("writing", 3, folder_id="library-folder", meta={"library": {"project_id": "writing"}}),
            record("pinned", 7, pinned=True, folder_id="folder-id"),
            record("archived", 10, archived=True),
            record("archived-and-pinned", 11, archived=True, pinned=True),
            record("other-user", 12, user_id="other"),
            record("share-snapshot", 13, user_id="shared-ordinary"),
        ])
        db.add(record("deleted", 15, folder_id="library-folder"))
        db.flush()
        db.delete(db.get(Chat, "deleted"))
        db.add_all([
            AgentSession(id="draft", user_id="owner", harness_session_id="draft-" + "2" * 32,
                         created_at=1, updated_at=20),
            AgentSession(id="helper", user_id="owner", harness_session_id="library-analysis",
                         created_at=1, updated_at=21),
        ])
        db.commit()

    assert listed_ids(client) == [paper_chat, "ordinary", "folder", "writing"]
    assert listed_ids(client, "/list", page=1, include_pinned=True) == [
        paper_chat, "pinned", "ordinary", "folder", "writing",
    ]
    assert listed_ids(client, "/pinned") == ["pinned"]
    assert listed_ids(client, include_folders=False) == ["ordinary"]


def test_history_pages_interleave_folder_and_top_level_conversations(chat_history):
    client, engine = chat_history
    with Session(engine) as db:
        db.add_all(
            record(f"chat-{idx:02}", 5, folder_id="folder-id" if idx % 2 else None)
            for idx in range(63)
        )
        db.add(record("pinned", 10, pinned=True))
        db.commit()

    assert listed_ids(client, page=1) == [f"chat-{idx:02}" for idx in range(60)]
    assert listed_ids(client, page=2) == ["chat-60", "chat-61", "chat-62"]
    assert listed_ids(client, page=3) == []


def test_folder_list_pages_owned_rows_without_reading_transcripts(chat_history):
    client, engine = chat_history
    with Session(engine) as db:
        db.add_all(
            record(f"folder-{idx:02}", 20 - idx, folder_id="folder-id", chat={"history": {"messages": {"m": {"content": "x" * 1000}}}})
            for idx in range(11)
        )
        db.add_all([
            record("pinned", 30, folder_id="folder-id", pinned=True),
            record("archived", 30, folder_id="folder-id", archived=True),
            record("other-folder", 30, folder_id="other-folder"),
            record("other-user", 30, folder_id="folder-id", user_id="other"),
        ])
        db.commit()

    first = client.get("/api/v1/chats/folder/folder-id/list", params={"page": 1})
    assert first.status_code == 200, first.text
    assert first.headers["X-Has-More"] == "true"
    assert first.json()[0] == {"title": "folder-00", "id": "folder-00", "created_at": 1, "updated_at": 20}
    assert [chat["id"] for chat in first.json()] == [f"folder-{idx:02}" for idx in range(10)]
    second = client.get("/api/v1/chats/folder/folder-id/list", params={"page": 2})
    assert second.headers["X-Has-More"] == "false"
    assert [chat["id"] for chat in second.json()] == ["folder-10"]
