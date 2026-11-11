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
from open_webui.routers import dsh_web, chats as chat_routes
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


def test_sidebar_location_uses_owned_metadata_even_when_transcript_cannot_be_read(chat_database):
    _insert_chat(chat_database, {})
    chat_database.execute(text("UPDATE chat SET chat = 'invalid JSON sentinel' WHERE id = 'chat-a'"))
    chat_database.commit()
    result = chat_routes.get_chat_location("chat-a", user=SimpleNamespace(id="owner"), db=chat_database)
    assert result.model_dump() == {
        "id": "chat-a", "title": "Original title", "created_at": 10, "updated_at": 20,
        "folder_id": "folder-a", "pinned": True, "archived": False,
    }
    with pytest.raises(HTTPException) as rejected:
        chat_routes.get_chat_location("chat-a", user=SimpleNamespace(id="other", role="admin"), db=chat_database)
    assert rejected.value.status_code == 404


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


def test_native_context_reuses_only_matching_owned_metadata(chat_database, monkeypatch):
    _insert_chat(chat_database, {
        "models": ["model-a"], "wangh_surface": "dsh", "harness_session_id": "history-chat-a",
    })
    metadata = Chats.get_chat_metadata_by_id_and_user_id("chat-a", "owner")
    read = Mock(side_effect=AssertionError("owned metadata must not be loaded twice"))
    monkeypatch.setattr(Chats, "get_chat_metadata_by_id_and_user_id", read)
    binding = SimpleNamespace(
        id="binding-a", chat_id="chat-a", user_id="owner", harness_session_id="history-chat-a",
        project_id=7, model_id="model-a", context_state={},
    )
    lookup = Mock(return_value=binding)
    monkeypatch.setattr(dsh_web.Agents, "get_session_by_chat", lookup)
    context = dsh_web._resolve_chat_context(SimpleNamespace(id="owner"), "chat-a", metadata=metadata)
    assert context.chat is metadata and context.session is binding
    for owner, chat_id in (("other", "chat-a"), ("owner", "other-chat")):
        with pytest.raises(HTTPException) as rejected:
            dsh_web._resolve_chat_context(SimpleNamespace(id=owner), chat_id, metadata=metadata)
        assert rejected.value.status_code == 404
    read.assert_not_called()
    lookup.assert_called_once_with("chat-a", "owner")


@pytest.mark.parametrize("materialized", [False, True])
def test_draft_workspace_navigation_does_not_parse_materialized_history(
    chat_database, monkeypatch, materialized
):
    draft_id = "draft-" + "e" * 32
    if materialized:
        chat_database.add(Chat(
            id=draft_id, user_id="owner", title="Original title", chat={},
            created_at=10, updated_at=20,
        ))
        chat_database.commit()
        chat_database.execute(
            text("UPDATE chat SET chat = 'invalid JSON sentinel' WHERE id = :id"),
            {"id": draft_id},
        )
        chat_database.commit()
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_: [])
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_: False)
    transcript = Mock(side_effect=AssertionError("workspace navigation must not read history"))
    monkeypatch.setattr(Chats, "get_chat_by_id", transcript)
    context = dsh_web.DshChatContext(
        chat_id=draft_id,
        chat=SimpleNamespace(user_id="owner", folder_id=None, chat={}),
        session=SimpleNamespace(
            id="persisted-draft-session", user_id="owner", chat_id=None,
            harness_session_id=draft_id, project_id=None, context_state={},
        ),
    )
    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="owner"), context)
    assert payload["chatPath"] == (f"/c/{draft_id}" if materialized else "/")
    transcript.assert_not_called()


def test_admin_title_list_defaults_to_latest_even_with_a_search_filter(chat_database):
    _insert_chat(chat_database, {})
    chat_database.add(Chat(
        id="latest", user_id="owner", title="Latest title", chat={},
        created_at=30, updated_at=40, archived=True,
    ))
    chat_database.execute(text("UPDATE chat SET chat = 'invalid JSON sentinel'"))
    chat_database.commit()
    rows = Chats.get_chat_list_by_user_id(
        "owner", include_archived=True, filter={"query": "title"}, title_only=True, db=chat_database,
    )
    assert [row.id for row in rows] == ["latest", "chat-a"]
    assert Chats.get_chat_list_by_user_id("other", title_only=True, db=chat_database) == []


def test_chat_state_metadata_remains_owner_scoped_and_does_not_read_transcripts(chat_database):
    _insert_chat(chat_database, {})
    chat_database.execute(text("UPDATE chat SET chat = 'invalid JSON sentinel'"))
    chat_database.commit()
    assert [row.id for row in Chats.get_chat_titles_by_ids_and_user_id(["chat-a", "absent"], "owner", db=chat_database)] == ["chat-a"]
    assert Chats.get_chat_titles_by_ids_and_user_id(["chat-a"], "other", db=chat_database) == []


def test_accepted_activity_advances_only_the_owned_timestamp_without_parsing_history(chat_database):
    _insert_chat(chat_database, {})
    chat_database.execute(text("UPDATE chat SET chat = 'invalid JSON sentinel'"))
    chat_database.commit()

    Chats.touch_chat_by_id_and_user_id("chat-a", "other", 90, db=chat_database)
    assert chat_database.execute(select(Chat.updated_at)).scalar_one() == 20
    Chats.touch_chat_by_id_and_user_id("chat-a", "owner", 40, db=chat_database)
    Chats.touch_chat_by_id_and_user_id("chat-a", "owner", 30, db=chat_database)

    assert tuple(chat_database.execute(select(
        Chat.created_at, Chat.updated_at, Chat.folder_id, Chat.pinned,
    )).one()) == (10, 40, "folder-a", True)
    assert chat_database.execute(text("SELECT chat FROM chat WHERE id = 'chat-a'")).scalar_one() == "invalid JSON sentinel"


def test_folder_chat_counts_match_the_sidebar_folder_list(chat_database):
    def add(chat_id, folder_id, *, user_id="owner", pinned=False, archived=False):
        chat_database.add(Chat(id=chat_id, user_id=user_id, title=chat_id, chat={}, created_at=1, updated_at=1,
                               archived=archived, pinned=pinned, meta={}, folder_id=folder_id))

    add("a", "course")
    add("b", "course")
    add("pinned", "course", pinned=True)
    add("archived", "notes", archived=True)
    add("loose", None)
    add("other-user", "course", user_id="someone-else")
    chat_database.commit()
    assert Chats.count_chats_by_folder_id("owner", db=chat_database) == {"course": 2}
