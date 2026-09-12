from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from open_webui.models import chats as chat_models
from open_webui.models.chats import Chat, ChatModel, Chats
from open_webui.models.agents import AgentSession
from open_webui.routers import dsh_web
from open_webui.utils.chat_ownership import has_explicit_dsh_binding


@pytest.fixture
def chat_database(monkeypatch):
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    AgentSession.__table__.create(engine)
    with Session(engine) as db:
        monkeypatch.setattr(
            chat_models, "get_db_context", lambda current=None: nullcontext(db if current is None else current)
        )
        yield db
    engine.dispose()


def _insert_chat(db, payload):
    db.add(Chat(
        id="chat-a", user_id="owner", title="Original title", chat=payload,
        created_at=10, updated_at=20, share_id="shared-a", archived=False,
        pinned=True, meta={"tags": ["research"]}, folder_id="folder-a", project_id=7,
    ))
    db.commit()
    db.expunge_all()


def test_metadata_query_returns_routing_fields_without_loading_or_sanitizing_history(chat_database, monkeypatch):
    payload = {
        "title": "Original title",
        "models": ["model-a"],
        "agentPreset": "standard",
        "params": {"reasoning_effort": "high", "temperature": 0.5},
        "wangh_surface": "dsh",
        "harness_session_id": "history-chat-a",
        "history": {"messages": {"original": {"content": "retained\u0000" + "x" * 100_000}}, "currentId": "original"},
        "messages": [{"content": "legacy output"}],
        "files": [{"id": "file-a", "content": "retained extraction"}],
        "output": {"image": "base64-image"},
    }
    _insert_chat(chat_database, payload)
    sanitizer = Mock(side_effect=AssertionError("metadata reads must not sanitize or write historical messages"))
    monkeypatch.setattr(Chats, "_sanitize_chat_row", sanitizer)
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    engine = chat_database.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = Chats.get_chat_metadata_by_id_and_user_id("chat-a", "owner", db=chat_database)
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert isinstance(result, ChatModel)
    assert result.chat == {key: value for key, value in payload.items() if key not in {"history", "messages", "files", "output"}}
    assert (result.id, result.user_id, result.title, result.folder_id, result.project_id) == (
        "chat-a", "owner", "Original title", "folder-a", 7,
    )
    assert (result.created_at, result.updated_at, result.share_id, result.pinned, result.meta) == (
        10, 20, "shared-a", True, {"tags": ["research"]},
    )
    assert not chat_database.identity_map
    assert len(statements) == 1 and statements[0].lstrip().upper().startswith("SELECT")
    assert "JSON_EXTRACT" in statements[0]
    sanitizer.assert_not_called()
    assert chat_database.execute(select(Chat.chat)).scalar_one() == payload


@pytest.mark.parametrize("binding", [
    {"wangh_surface": "dsh"},
    {"wanghSurface": "dsh"},
    {"harness_session_id": "native-a"},
    {"dsh_session_id": "native-a"},
])
def test_owned_metadata_retains_native_binding_and_rejects_other_owners(chat_database, binding):
    _insert_chat(chat_database, {"model_id": "model-a", **binding})
    result = Chats.get_chat_metadata_by_id_and_user_id("chat-a", "owner", db=chat_database)
    assert result.chat == {"model_id": "model-a", **binding}
    assert has_explicit_dsh_binding(result.chat)
    assert Chats.get_chat_metadata_by_id_and_user_id("chat-a", "other", db=chat_database) is None
    assert Chats.get_chat_metadata_by_id_and_user_id("absent", "owner", db=chat_database) is None


def test_legacy_metadata_remains_detectable_without_fetching_its_branch_tree(chat_database):
    _insert_chat(chat_database, {"model": "model-a", "history": {"messages": {"branch": {"content": "original"}}}})
    result = Chats.get_chat_metadata_by_id_and_user_id("chat-a", "owner", db=chat_database)
    assert result.chat == {"model": "model-a"}
    assert not has_explicit_dsh_binding(result.chat)


def test_metadata_query_does_not_flush_a_callers_pending_chat_changes(chat_database):
    _insert_chat(chat_database, {"wangh_surface": "dsh"})
    pending = chat_database.get(Chat, "chat-a")
    pending.title = "Uncommitted title"
    result = Chats.get_chat_metadata_by_id_and_user_id("chat-a", "owner", db=chat_database)
    assert result.title == "Original title"
    assert pending in chat_database.dirty


def test_native_metadata_does_not_parse_the_archived_transcript(chat_database):
    _insert_chat(chat_database, {"models": ["old-model"]})
    chat_database.add(AgentSession(
        id="binding-a", user_id="owner", chat_id="chat-a",
        harness_session_id="native-a", model_id="current-model",
        context_state={"agent_preset": "standard"}, created_at=10, updated_at=20,
    ))
    chat_database.execute(text("UPDATE chat SET chat = 'invalid JSON sentinel' WHERE id = 'chat-a'"))
    chat_database.commit()
    result = Chats.get_chat_metadata_by_id_and_user_id("chat-a", "owner", db=chat_database)
    assert result.chat == {
        "title": "Original title", "models": ["current-model"],
        "wangh_surface": "dsh", "harness_session_id": "native-a",
        "agentPreset": "standard",
    }


def test_native_context_uses_owned_metadata_and_retains_the_existing_binding(chat_database, monkeypatch):
    _insert_chat(chat_database, {
        "models": ["model-a"], "wangh_surface": "dsh", "harness_session_id": "history-chat-a",
        "history": {"messages": {"original": {"content": "retained"}}},
    })
    monkeypatch.setattr(
        Chats, "get_chat_by_id", Mock(side_effect=AssertionError("native routes must not load the legacy transcript"))
    )
    binding = SimpleNamespace(
        id="binding-a", chat_id="chat-a", user_id="owner", harness_session_id="history-chat-a",
        project_id=7, model_id="model-a", context_state={},
    )
    lookup = Mock(return_value=binding)
    monkeypatch.setattr(dsh_web.Agents, "get_session_by_chat", lookup)
    context = dsh_web._resolve_chat_context(SimpleNamespace(id="owner"), "chat-a")
    assert context.session is binding
    assert context.harness_session_id == "history-chat-a"
    assert "history" not in context.chat.chat
    lookup.assert_called_once_with("chat-a", "owner")
    with pytest.raises(HTTPException) as missing:
        dsh_web._resolve_chat_context(SimpleNamespace(id="other"), "chat-a")
    assert missing.value.status_code == 404
    assert lookup.call_count == 1
