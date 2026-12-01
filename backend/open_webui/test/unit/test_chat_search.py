from contextlib import nullcontext
import asyncio
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from fastapi import HTTPException, Response

from open_webui.models import chats as chat_models
from open_webui.models import folders as folder_models
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat, Chats
from open_webui.routers import chats, dsh_web, files
from open_webui.models.files import FileModel
from open_webui.models.agents import AgentSession
from open_webui.models.folders import Folder
from open_webui.storage import provider
from open_webui.utils.chat_search import chat_search_snippet, parse_chat_search
from open_webui.utils import chat_search_cache


def test_search_matches_native_history_and_keeps_harness_matches_user_scoped(monkeypatch):
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    ChatMessage.__table__.create(engine)
    with Session(engine) as db:
        for chat_id, user_id, payload in [
            ("legacy", "owner", {"history": {"messages": {"m": {"content": "specific phrase"}}}}),
            ("native", "owner", {"wangh_surface": "dsh"}),
            ("foreign", "other", {"wangh_surface": "dsh"}),
        ]:
            db.add(Chat(id=chat_id, user_id=user_id, title="Title", chat=payload, created_at=1, updated_at=1))
        db.commit()
        monkeypatch.setattr(chat_models, "get_db_context", lambda _: nullcontext(db))
        monkeypatch.setattr(chat_models.Folders, "search_folders_by_names", lambda *_args: [])
        result = Chats.get_chats_by_user_id_and_search_text(
            "owner", "specific phrase", db=db, matched_chat_ids=["native", "foreign"]
        )
        assert {chat.id for chat in result} == {"legacy", "native"}
    engine.dispose()


@pytest.mark.asyncio
async def test_harness_search_uses_current_session_and_filters_foreign_worker_hits(monkeypatch):
    monkeypatch.setattr(Chats, "get_harness_search_sessions", lambda user_id, **_kwargs: [
        {"chat_id": "chat-a", "session_id": "edited-a", "context_state": {}},
        {"chat_id": "chat-b", "session_id": "session-b", "context_state": {}},
    ])
    monkeypatch.setattr(chats, "select_harness_worker", lambda *_args, **_kwargs: "http://worker-a")
    monkeypatch.setattr(chats, "harness_worker_headers", lambda: {})
    rpc = AsyncMock(return_value={"items": [
        {"sessionId": "edited-a", "snippet": "Visible answer"},
        {"sessionId": "old-a", "snippet": "Replaced answer"},
        {"sessionId": "foreign", "snippet": "Other user"},
    ]})
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    assert await chats._search_harness_chats("owner", "answer") == {"chat-a": "Visible answer"}
    assert rpc.call_args.args[2] == {"query": "answer", "sessionIds": ["edited-a", "session-b"]}


@pytest.mark.asyncio
async def test_partial_search_keeps_healthy_workers_and_pages_before_timeout(monkeypatch):
    sessions = [
        {"chat_id": chat_id, "session_id": chat_id, "context_state": {}}
        for chat_id in ("healthy", "first-page", "timed-out")
    ]
    monkeypatch.setattr(chats, "select_harness_worker", lambda session_id, **_: (
        "http://healthy" if session_id == "healthy" else "http://broken"
    ))
    monkeypatch.setattr(chats, "harness_worker_headers", lambda: {})

    async def rpc(target, _method, payload, **_):
        if target.base_url == "http://healthy/agent":
            return {"items": [{"sessionId": "healthy", "snippet": "Healthy match"}]}
        if "first-page" in payload["sessionIds"]:
            return {"items": [{"sessionId": "first-page", "snippet": "Earlier match"}], "hasMore": True}
        raise TimeoutError()

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    partial = set()
    assert await chats._search_harness_chats("owner", "match", sessions=sessions, partial=partial) == {
        "healthy": "Healthy match", "first-page": "Earlier match",
    }
    assert partial == {"http://broken"}


@pytest.mark.asyncio
async def test_strict_search_failure_cancels_and_awaits_other_workers(monkeypatch):
    sessions = [
        {"chat_id": chat_id, "session_id": chat_id, "context_state": {}}
        for chat_id in ("pending", "broken")
    ]
    monkeypatch.setattr(chats, "select_harness_worker", lambda session_id, **_: f"http://{session_id}")
    monkeypatch.setattr(chats, "harness_worker_headers", lambda: {})
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def rpc(target, *_args, **_kwargs):
        if target.base_url == "http://broken/agent":
            await started.wait()
            raise TimeoutError()
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    with pytest.raises(TimeoutError):
        await chats._search_harness_chats("owner", "match", sessions=sessions)
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_failed_worker_is_skipped_after_waiting_for_search_capacity(monkeypatch):
    sessions = [
        {"chat_id": str(index), "session_id": str(index), "context_state": {}}
        for index in range(257)
    ]
    monkeypatch.setattr(chats, "select_harness_worker", lambda *_args, **_kwargs: "http://broken")
    monkeypatch.setattr(chats, "harness_worker_headers", lambda: {})
    started = asyncio.Event()
    release = asyncio.Event()

    async def rpc(*_args, **_kwargs):
        started.set()
        await release.wait()
        raise TimeoutError()

    mock_rpc = AsyncMock(side_effect=rpc)
    monkeypatch.setattr(dsh_web, "_target_rpc", mock_rpc)
    partial = set()
    task = asyncio.create_task(chats._search_harness_chats(
        "owner", "match", sessions=sessions, partial=partial, semaphore=asyncio.Semaphore(1),
    ))
    await asyncio.wait_for(started.wait(), 1)
    release.set()
    assert await asyncio.wait_for(task, 1) == {}
    assert partial == {"http://broken"}
    assert mock_rpc.await_count == 1


@pytest.mark.asyncio
async def test_missing_original_file_keeps_extracted_text_and_does_not_rewrite_record(monkeypatch, tmp_path):
    monkeypatch.setattr(provider, "UPLOAD_DIR", str(tmp_path))
    original = FileModel(
        id="document", user_id="owner", filename="document.docx",
        path=str(tmp_path / "absent.docx"), data={"content": "Retained extraction"},
        meta={"content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
        created_at=1, updated_at=1,
    )
    monkeypatch.setattr(files.Files, "get_file_by_id", lambda *_args, **_kwargs: original)
    result = await files.get_file_by_id("document", SimpleNamespace(id="owner", role="user"), db=object())
    assert result.meta["content_available"] is False
    assert result.data["content"] == "Retained extraction"
    assert "content_available" not in original.meta


def test_local_file_size_only_counts_present_uploads(monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "empty.txt").touch()
    (uploads / "data.txt").write_bytes(b"actual bytes")
    (tmp_path / "outside.txt").write_bytes(b"outside upload storage")
    (uploads / "link.txt").symlink_to(tmp_path / "outside.txt")
    monkeypatch.setattr(provider, "UPLOAD_DIR", str(uploads))
    size = provider.LocalStorageProvider.get_file_size
    assert size(str(uploads / "empty.txt")) == 0
    assert size(str(uploads / "data.txt")) == 12
    assert size(str(uploads / "absent.txt")) is None
    assert size(str(tmp_path / "outside.txt")) is None
    assert size(str(uploads / "link.txt")) is None


@pytest.fixture
def search_database(monkeypatch, tmp_path):
    postgres = os.environ.get("SEARCH_TEST_POSTGRES_URL")
    schema = f"search_{uuid.uuid4().hex}"
    if postgres:
        admin = create_engine(postgres)
        with admin.begin() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
        engine = create_engine(postgres, connect_args={"options": f"-csearch_path={schema}"})
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE agent_workspace (id VARCHAR PRIMARY KEY)")
    else:
        engine = create_engine(f"sqlite:///{tmp_path / 'search.db'}")
    for table in (Chat, ChatMessage, AgentSession, Folder):
        table.__table__.create(engine)
    monkeypatch.setattr(chat_models, "get_db", lambda: Session(engine))
    monkeypatch.setattr(chat_models, "get_db_context", lambda db=None: nullcontext(db) if db is not None else Session(engine))
    monkeypatch.setattr(folder_models, "get_db_context", lambda db=None: nullcontext(db) if db is not None else Session(engine))
    monkeypatch.setattr(chats, "harness_worker_headers", lambda: {})
    yield engine
    engine.dispose()
    if postgres:
        with admin.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()


def add_chat(db, chat_id, content="", *, native=False, **values):
    payload = {"wangh_surface": "dsh"} if native else {"messages": [{"content": content}]}
    record = {"id": chat_id, "user_id": "owner", "title": "Title", "chat": payload, "created_at": 1, "updated_at": 1, **values}
    db.add(Chat(**record))
    db.flush()
    if native:
        db.add(AgentSession(id=chat_id, user_id=record["user_id"], chat_id=chat_id,
                            harness_session_id=chat_id, context_state={}, created_at=1, updated_at=1))


def test_search_terms_match_across_title_body_and_native_content(search_database):
    with Session(search_database) as db:
        add_chat(db, "phrase", "alpha beta", updated_at=1)
        add_chat(db, "scattered", "beta arrives later", title="Alpha report", updated_at=10)
        add_chat(db, "native", native=True, title="Alpha report")
        add_chat(db, "foreign", native=True, title="Alpha report", user_id="other")
        add_chat(db, "absent", "only alpha")
        db.commit()
    rows = Chats.get_chats_by_user_id_and_search_text(
        "owner", "alpha beta", matched_term_ids={"beta": ["native", "foreign"]}
    )
    assert [row.id for row in rows] == ["phrase", "scattered", "native"]


def test_literal_chinese_and_wildcards_are_not_sql_patterns(search_database):
    with Session(search_database) as db:
        add_chat(db, "literal", "模型的价格为 100% path_name")
        add_chat(db, "other", "1000 pathXname")
        db.commit()
    for query in ("模型 价格", "100%", "path_name"):
        assert [row.id for row in Chats.get_chats_by_user_id_and_search_text("owner", query)] == ["literal"]


def test_filters_are_consistent_for_sql_and_native_sessions(search_database):
    with Session(search_database) as db:
        db.add(Folder(id="f", user_id="owner", name="Project A", created_at=1, updated_at=1))
        add_chat(db, "archived", native=True, folder_id="f", archived=True, pinned=True, meta={"tags": ["work"]})
        add_chat(db, "active", native=True)
        add_chat(db, "foreign", native=True, user_id="other", folder_id="f", archived=True, pinned=True)
        db.commit()
    query = "FOLDER:Project_A ARCHIVED:TRUE PINNED:true TAG:work"
    assert [row.id for row in Chats.get_chats_by_user_id_and_search_text("owner", query)] == ["archived"]
    assert [row["chat_id"] for row in Chats.get_harness_search_sessions("owner", search_text=query)] == ["archived"]
    assert Chats.get_chats_by_user_id_and_search_text("owner", "folder:absent") == []
    assert Chats.get_harness_search_sessions("owner", search_text="folder:absent") == []
    assert {row["chat_id"] for row in Chats.get_harness_search_sessions("owner", archived=None)} == {"archived", "active"}
    assert [row["chat_id"] for row in Chats.get_harness_search_sessions("owner", archived=True)] == ["archived"]
    # A revision already seen keeps its binding; a new revision of the record is read again.
    with Session(search_database) as db:
        record = db.get(Chat, "active")
        record.chat = {"title": "Now native OpenWebUI"}
        db.commit()
    assert {row["chat_id"] for row in Chats.get_harness_search_sessions("owner", archived=None)} == {"archived", "active"}
    with Session(search_database) as db:
        db.get(Chat, "active").updated_at += 1
        db.commit()
    assert {row["chat_id"] for row in Chats.get_harness_search_sessions("owner", archived=None)} == {"archived"}


def test_saved_message_rows_supply_search_snippets(search_database):
    with Session(search_database) as db:
        add_chat(db, "row")
        db.add(ChatMessage(id="m", chat_id="row", user_id="owner", role="assistant", content="A visible needle", created_at=1))
        db.add(ChatMessage(id="foreign", chat_id="row", user_id="other", role="assistant", content="private needle", created_at=2))
        add_chat(db, "structured")
        db.add(ChatMessage(id="blocks", chat_id="structured", user_id="owner", role="assistant", content=[
            {"type": "text", "text": "模型价格"}, {"type": "image_url", "image_url": {"url": "https://private.example/image"}},
        ], created_at=1))
        db.commit()
    assert [row.id for row in Chats.get_chats_by_user_id_and_search_text("owner", "needle")] == ["row"]
    assert Chats.get_search_message_contents("owner", ["row"], "needle") == {"row": "A visible needle"}
    assert [row.id for row in Chats.get_chats_by_user_id_and_search_text("owner", "模型 价格")] == ["structured"]
    assert Chats.get_chats_by_user_id_and_search_text("owner", "private.example") == []
    assert Chats.get_search_message_contents("owner", ["structured"], "价格")
    parsed = parse_chat_search("FOLDER:Project_A 模型 价格")
    assert parsed.terms == ("模型", "价格")
    assert "价格" in chat_search_snippet({"messages": [{"content": [{"type": "text", "text": "模型价格"}]}]}, parsed)


def request_stub(redis=None, disconnected=False):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=redis)),
                           is_disconnected=AsyncMock(return_value=disconnected))


@pytest.mark.asyncio
async def test_native_paging_finds_all_75_hits_and_reuses_search_across_web_workers(search_database, monkeypatch):
    with Session(search_database) as db:
        for index in range(75):
            add_chat(db, f"native-{index:03}", native=True, updated_at=100 - index)
        add_chat(db, "foreign", native=True, user_id="other")
        db.commit()
    calls = []
    async def rpc(_target, _method, payload, **_kwargs):
        calls.append(payload)
        ids = payload["sessionIds"]
        assert "foreign" not in ids
        return {"items": [{"sessionId": item, "snippet": "needle"} for item in ids[:20]], "hasMore": len(ids) > 20}
    monkeypatch.setattr(chats, "select_harness_worker", lambda *_args, **_kwargs: "http://worker")
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    cache = {}
    async def cache_set(key, value, **_kwargs):
        cache[key] = value
    redis = SimpleNamespace(get=AsyncMock(side_effect=lambda key: cache.get(key)), set=AsyncMock(side_effect=cache_set))
    response = Response()
    first = await chats.search_user_chats(request_stub(redis), response, "needle", page=1, search_id=None, user=SimpleNamespace(id="owner"))
    assert len(first) == 60
    assert response.headers["X-Has-More"] == "true"
    assert response.headers["X-Search-Partial"] == "false"
    assert len(calls) == 4
    search_id = response.headers["X-Search-Id"]
    chat_search_cache._local.clear()
    response = Response()
    second = await chats.search_user_chats(request_stub(redis), response, "needle", page=2, search_id=search_id, user=SimpleNamespace(id="owner"))
    assert len(calls) == 4
    assert response.headers["X-Has-More"] == "false"
    assert [row.id for row in first + second] == [f"native-{index:03}" for index in range(75)]
    assert await chat_search_cache.load_search_snapshot(redis, "other", search_id, "needle") is None
    assert await chat_search_cache.load_search_snapshot(redis, "owner", search_id, "changed") is None
    with Session(search_database) as db:
        db.query(Chat).filter_by(id="native-070").delete()
        db.query(Chat).filter_by(id="native-010").delete()
        db.query(Chat).filter_by(id="native-065").update({"updated_at": 1000})
        db.commit()
    refreshed = await chats.search_user_chats(request_stub(redis), Response(), "needle", page=2, search_id=search_id, user=SimpleNamespace(id="owner"))
    assert "native-070" not in [row.id for row in refreshed]
    assert [row.id for row in refreshed] == [f"native-{index:03}" for index in range(60, 75) if index != 70]
    cache.clear()
    chat_search_cache._local.clear()
    response = Response()
    restarted = await chats.search_user_chats(request_stub(redis), response, "needle", page=2, search_id=search_id, user=SimpleNamespace(id="owner"))
    assert response.headers["X-Search-Reset"] == "true"
    assert restarted[0].id == "native-065"


@pytest.mark.asyncio
async def test_local_phase_returns_while_native_worker_is_unavailable(search_database, monkeypatch):
    with Session(search_database) as db:
        add_chat(db, "native", native=True, title="needle")
        db.commit()
    rpc = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    rows = await chats.search_user_chats(request_stub(), Response(), "needle", page=1, search_id=None, user=SimpleNamespace(id="owner"), local_only=True)
    assert [row.id for row in rows] == ["native"]
    rpc.assert_not_called()


@pytest.mark.asyncio
async def test_worker_failure_keeps_local_results_and_marks_search_incomplete(search_database, monkeypatch):
    with Session(search_database) as db:
        add_chat(db, "local", "needle")
        add_chat(db, "broken", native=True)
        db.commit()
    monkeypatch.setattr(chats, "select_harness_worker", lambda *_args, **_kwargs: "http://worker")
    monkeypatch.setattr(dsh_web, "_target_rpc", AsyncMock(side_effect=TimeoutError()))
    response = Response()
    rows = await chats.search_user_chats(request_stub(), response, "needle", page=1, search_id=None, user=SimpleNamespace(id="owner"))
    assert [row.id for row in rows] == ["local"]
    assert rows[0].snippet == "needle"
    assert response.headers["X-Search-Partial"] == "true"
    assert "X-Search-Id" not in response.headers


@pytest.mark.asyncio
async def test_retired_worker_does_not_fail_the_whole_search(search_database, monkeypatch):
    with Session(search_database) as db:
        add_chat(db, "local", "needle")
        add_chat(db, "retired", native=True)
        db.commit()

    def unavailable(*_args, **_kwargs):
        raise chats.HarnessPoolConfigurationError("Retired worker")

    monkeypatch.setattr(chats, "select_harness_worker", unavailable)
    response = Response()
    rows = await chats.search_user_chats(request_stub(), response, "needle", page=1, search_id=None, user=SimpleNamespace(id="owner"))
    assert [row.id for row in rows] == ["local"]
    assert response.headers["X-Search-Partial"] == "true"


@pytest.mark.asyncio
async def test_disconnecting_cancels_native_search(search_database, monkeypatch):
    with Session(search_database) as db:
        add_chat(db, "native", native=True)
        db.commit()
    cancelled = asyncio.Event()
    async def pending(*_args, **_kwargs):
        try:
            await asyncio.Future()
        finally:
            cancelled.set()
    monkeypatch.setattr(chats, "select_harness_worker", lambda *_args, **_kwargs: "http://worker")
    monkeypatch.setattr(dsh_web, "_target_rpc", pending)
    with pytest.raises(HTTPException) as failure:
        await chats.search_user_chats(request_stub(disconnected=True), Response(), "needle", page=1, search_id=None, user=SimpleNamespace(id="owner"))
    assert failure.value.status_code == 499
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_unfiltered_search_includes_pinned_and_folder_chats_without_native_calls(search_database, monkeypatch):
    with Session(search_database) as db:
        add_chat(db, "pinned", native=True, pinned=True)
        add_chat(db, "folder", native=True, folder_id="f")
        add_chat(db, "archived", archived=True)
        db.commit()
    rpc = AsyncMock()
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    rows = await chats.search_user_chats(request_stub(), Response(), "", page=1, search_id=None, user=SimpleNamespace(id="owner"))
    assert {row.id for row in rows} == {"pinned", "folder"}
    rpc.assert_not_called()


def test_legacy_preview_size_is_checked_in_sql_before_deserializing(monkeypatch):
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([
            Chat(id="small", user_id="owner", title="Small", chat={"messages": []}, created_at=1, updated_at=1),
            Chat(id="large", user_id="owner", title="Large", chat={"messages": ["x" * 1000]}, created_at=1, updated_at=1),
            Chat(id="foreign-large", user_id="other", title="Private", chat={"messages": ["x" * 1000]}, created_at=1, updated_at=1),
        ])
        db.commit()
        monkeypatch.setattr(chat_models, "get_db_context", lambda _: nullcontext(db))
        assert Chats.get_chat_by_id_and_user_id("small", "owner", db=db, max_payload_chars=100).id == "small"
        with pytest.raises(ValueError, match="too large to preview"):
            Chats.get_chat_by_id_and_user_id("large", "owner", db=db, max_payload_chars=100)
        assert Chats.get_chat_by_id_and_user_id("foreign-large", "owner", db=db, max_payload_chars=100) is None
        assert Chats.get_chat_by_id_and_user_id("large", "owner", db=db).id == "large"
    engine.dispose()
