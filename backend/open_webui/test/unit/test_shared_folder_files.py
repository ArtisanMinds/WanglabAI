import asyncio
import json
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from open_webui.models.agents import AgentSession
from open_webui.models.chats import Chat, Chats
from open_webui.models import chats as chat_models
from open_webui.routers import agent_files, dsh_web
from open_webui.utils.agent_workspace import conversation_workspace_path
from open_webui.utils.dsh_scope_wire import ScopedStreams


def request():
    return Request({"type": "http", "method": "GET", "path": "/files",
        "query_string": b"", "headers": []})


@pytest.fixture
def folder_database(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Chat.__table__.create(engine)
    AgentSession.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    queries = []
    event.listen(engine, "before_cursor_execute", lambda _c, _cur, sql, *_args: queries.append(sql))

    @contextmanager
    def database():
        with sessions() as db:
            yield db

    monkeypatch.setattr(agent_files, "get_db", database)
    monkeypatch.setattr(chat_models, "get_db_context", lambda db=None: nullcontext(db) if db is not None else database())
    user = SimpleNamespace(id="owner")
    root = "/home/user/workspace/.folders/work"
    folders = [SimpleNamespace(id="work", name="Project", parent_id=None, meta={"workspace_root": root})]
    monkeypatch.setattr(agent_files.Folders, "get_folders_by_user_id", lambda owner: folders if owner == user.id else [])
    roots = {"old": conversation_workspace_path(None, user.id, "old"),
        "second": conversation_workspace_path(None, user.id, "second"), "new": root}
    with database() as db:
        for chat_id, owner, folder in [("old", "owner", "work"), ("second", "owner", "work"),
            ("new", "owner", "work"), ("outside", "owner", "elsewhere"), ("foreign", "other", "work")]:
            db.add(Chat(id=chat_id, user_id=owner, title=f"Title {chat_id}", folder_id=folder,
                chat={"history": {"messages": {"large": {"content": "not loaded" * 1000}}}},
                created_at=1, updated_at=2, meta={}, archived=False))
            db.add(AgentSession(id=f"session-{chat_id}", user_id=owner, chat_id=chat_id,
                harness_session_id=f"native-{chat_id}", created_at=1, updated_at=2,
                context_state={"workspace_root": roots.get(chat_id, conversation_workspace_path(None, owner, chat_id)),
                    "private_history": "not projected" * 1000}))
        db.commit()
    queries.clear()
    yield SimpleNamespace(user=user, root=root, roots=roots, db=database, queries=queries)
    engine.dispose()


def context(fixture, chat_id):
    return dsh_web.DshChatContext(chat_id=chat_id,
        chat=SimpleNamespace(user_id=fixture.user.id, folder_id="work", chat={}),
        session=SimpleNamespace(user_id=fixture.user.id, harness_session_id=f"native-{chat_id}",
            context_state={"workspace_root": fixture.roots[chat_id]}))


def envelope(method, path):
    return {"rpcId": "read", "method": f"workspaceFiles.{method}",
        "payload": {"sessionId": "native-new", "path": path}}


def result(response):
    return json.loads(response.body)["result"]


def test_folder_scope_is_identical_for_all_members_and_projects_no_history(folder_database):
    f = folder_database
    a = agent_files._workspace_scope(f.user, None, chat_id="old")
    b = agent_files._workspace_scope(f.user, None, chat_id="new")
    direct = agent_files._workspace_scope(f.user, None, folder_id="work")
    assert a == b == direct
    assert a.root == f.root
    assert {source.chat_id for source in a.sources} == {"old", "second"}
    assert all("chat.chat AS" not in sql and "agent_session.context_state AS" not in sql for sql in f.queries)
    with pytest.raises(HTTPException) as denied:
        agent_files._workspace_scope(SimpleNamespace(id="other"), None, folder_id="work")
    assert denied.value.status_code == 404


@pytest.mark.asyncio
async def test_duplicate_names_remain_in_original_roots_and_use_one_batched_reader(folder_database, monkeypatch):
    f = folder_database
    calls = []

    async def proxy(proxied, owner, method):
        assert owner.id == f.user.id
        if method == "files/list/batch":
            paths = (await proxied.json())["directories"]
            calls.append(paths)
            return {"directories": {path: {"entries": [{"name": "same.md", "type": "file", "size": 10}]}
                for path in paths}}, 200
        assert method == "files/list"
        assert proxied.query_params["directory"] == f.roots["old"]
        return {"entries": [{"name": "same.md", "type": "file", "size": 10}]}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    monkeypatch.setattr(agent_files, "_stored_file_sources", lambda *_args: {})
    scope = agent_files._workspace_scope(f.user, None, chat_id="new")
    listing = await agent_files.list_workspace_directory(request(), f.user, ".", scope)
    assert len(calls) == 1
    assert set(calls[0]) == {f.root, f.roots["old"], f.roots["second"]}
    assert {entry["name"] for entry in listing["entries"]} == {"same.md", "Title old", "Title second"}
    assert next(entry for entry in listing["entries"] if entry["name"] == "same.md")["absolute_path"] == f.root + "/same.md"
    previous = await agent_files.list_workspace_directory(request(), f.user, ".conversation-files/old", scope)
    assert previous["entries"][0]["path"] == ".conversation-files/old/same.md"
    assert previous["entries"][0]["absolute_path"] == f.roots["old"] + "/same.md"
    with pytest.raises(HTTPException):
        agent_files._mutable_workspace_path(scope, ".conversation-files/old")


@pytest.mark.asyncio
async def test_native_folder_views_keep_cwd_and_return_the_same_sources(folder_database, monkeypatch):
    f = folder_database
    captured = []

    async def listing(_request, _user, path, scope):
        captured.append((path, scope.root))
        return {"path": path, "entries": [{"name": "Title old", "type": "directory",
            "path": ".conversation-files/old", "absolute_path": f.roots["old"], "shared": True}]}

    monkeypatch.setattr(dsh_web, "list_workspace_directory", listing)
    old, new = context(f, "old"), context(f, "new")
    a = result(await dsh_web._proxy_workspace_resource(request(), f.user, old, envelope("list", old.workspace_root)))
    b = result(await dsh_web._proxy_workspace_resource(request(), f.user, new, envelope("list", new.workspace_root)))
    assert a == b
    assert a["value"]["entries"][0]["path"] == ".folder-files/.conversation-files/old"
    assert captured == [(".", f.root), (".", f.root)]
    assert old.workspace_root == f.roots["old"] and new.workspace_root == f.root


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_status", [404, 405])
async def test_native_post_list_fallback_is_bodyless_get_and_uses_native_file_kind(
    folder_database, monkeypatch, batch_status,
):
    f = folder_database
    retained = context(f, "old")
    receives = []
    executor_reads = []

    def native_request(path):
        wire = json.dumps({"type": "client-request", "rpcId": "list", "method": "workspaceFiles/list",
            "payload": {"args": {"workspaceFileScopeId": "native-old", "path": path}}}).encode()
        receive_count = 0

        async def receive():
            nonlocal receive_count
            receive_count += 1
            receives.append(receive_count)
            assert receive_count == 1, "Directory fallback reread the consumed native POST body"
            return {"type": "http.request", "body": wire, "more_body": False}

        return Request({"type": "http", "method": "POST", "path": "/api/workspaceFiles/list",
            "query_string": b"", "headers": [(b"content-type", b"application/json"),
                (b"content-length", str(len(wire)).encode())]}, receive)

    async def proxy(proxied, _owner, method):
        if method == "files/list/batch":
            assert proxied.method == "POST"
            assert set((await proxied.json())["directories"]) == {f.root, f.roots["old"], f.roots["second"]}
            raise HTTPException(batch_status, "Older executor has no batch reader")
        assert method == "files/list" and proxied.method == "GET"
        assert "content-length" not in proxied.headers
        assert await proxied.body() == b""
        executor_reads.append(proxied.query_params["directory"])
        # Exercise the real REST _directory_listing projection, not a native stub.
        return {"entries": [{"name": "same.md", "type": "file", "size": 10}]}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    monkeypatch.setattr(agent_files, "_stored_file_sources", lambda *_args: {})
    response = result(await asyncio.wait_for(dsh_web._proxy_http(
        native_request(retained.workspace_root), "api/workspaceFiles/list", f.user, context=retained), 1))
    assert response["ok"] is True
    entries = response["value"]["entries"]
    assert next(item for item in entries if item["name"] == "same.md")["type"] == "file"
    assert next(item for item in entries if item["name"] == "Title old")["shared"] is True
    path = retained.workspace_root + "/.folder-files/.conversation-files/old"
    child = result(await asyncio.wait_for(dsh_web._proxy_http(
        native_request(path), "api/workspaceFiles/list", f.user, context=retained), 1))
    assert child["value"]["entries"][0]["type"] == "file"
    assert child["value"]["entries"][0]["path"] == ".folder-files/.conversation-files/old/same.md"
    assert child["value"]["entries"][0]["absolute_path"] == f.roots["old"] + "/same.md"
    assert receives == [1, 1]
    assert executor_reads.count(f.roots["old"]) == 2


@pytest.mark.asyncio
async def test_retained_native_context_withdraws_a_removed_source_before_executor_read(folder_database, monkeypatch):
    f = folder_database
    retained = context(f, "new")
    virtual = retained.workspace_root + "/.folder-files/.conversation-files/old/same.md"
    scope = agent_files.shared_folder_workspace_scope(f.user, "new")
    assert dsh_web._folder_resource_path(retained, f.user, scope, virtual).path == f.roots["old"] + "/same.md"
    with f.db() as db:
        db.query(Chat).filter(Chat.id == "old").update({Chat.folder_id: None})
        db.commit()
    read = AsyncMock()
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", read)
    response = result(await dsh_web._proxy_workspace_resource(request(), f.user, retained, envelope("stat", virtual)))
    assert response["ok"] is False
    assert response["error"]["code"] == "workspace-file/outside-workspace"
    read.assert_not_awaited()
    assert retained.chat.folder_id == "work"
    with f.db() as db:
        assert db.query(AgentSession.context_state).filter(AgentSession.chat_id == "old").scalar()["workspace_root"] == f.roots["old"]


@pytest.mark.asyncio
async def test_native_preview_uses_original_root_and_absolute_reference(folder_database, monkeypatch):
    f = folder_database
    retained = context(f, "new")
    upstream = SimpleNamespace(status=200, headers={"content-length": "10", "etag": '"version"'}, release=Mock())
    read = AsyncMock(return_value=upstream)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", read)
    virtual = retained.workspace_root + "/.folder-files/.conversation-files/old/same.md"
    response = result(await dsh_web._proxy_workspace_resource(request(), f.user, retained, envelope("stat", virtual)))
    assert response["ok"] is True
    assert read.call_args.args[3] == f.roots["old"] + "/same.md"
    assert read.call_args.kwargs["workspace_root"] == f.roots["old"]
    assert response["value"]["absolutePath"] == f.roots["old"] + "/same.md"
    upstream.release.assert_called_once()


@pytest.mark.asyncio
async def test_executor_root_validation_refuses_symlink_redirect(monkeypatch):
    root = "/home/user/workspace/.folders/work"
    resolve = AsyncMock(return_value="/home/user/workspace/.folders/other")
    monkeypatch.setattr(dsh_web, "_resolve_workspace_directory", resolve)
    with pytest.raises(HTTPException) as denied:
        await agent_files.validate_executor_workspace_root(request(), SimpleNamespace(id="owner"), root)
    assert denied.value.status_code == 403
    assert resolve.call_args.args[2].workspace_root == "/home/user/workspace"


@pytest.mark.asyncio
async def test_official_native_remote_authorizes_original_paths_before_byte_reader(folder_database, monkeypatch):
    f = folder_database
    retained = context(f, "new")
    original = f.roots["old"] + "/same.md"
    incoming = json.dumps({"type": "client-request", "rpcId": "read", "method": "workspaceFiles/stat",
        "payload": {"args": {"workspaceFileScopeId": "native-new", "path": original}}}).encode()

    async def receive():
        return {"type": "http.request", "body": incoming, "more_body": False}

    carrier = Request({"type": "http", "method": "POST", "path": "/api/workspaceFiles/stat",
        "query_string": b"", "headers": []}, receive)
    upstream = SimpleNamespace(status=200, headers={"content-length": "10", "etag": '"version"'}, release=Mock())
    opening = AsyncMock(return_value=upstream)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opening)
    response = result(await dsh_web._proxy_http(carrier, "api/workspaceFiles/stat", f.user, context=retained))
    assert response["ok"] is True
    assert response["value"]["absolutePath"] == original
    assert opening.call_args.args[3] == original
    assert opening.call_args.kwargs["workspace_root"] == f.roots["old"]


@pytest.mark.asyncio
async def test_original_reference_watch_open_is_narrowly_translated_then_withdrawn(folder_database):
    f = folder_database
    retained = context(f, "new")
    frame = {"type": "open", "streamId": "watch", "endpoint": "workspaceFiles/changes",
        "payload": {"args": {"workspaceFileScopeId": "native-new", "path": f.roots["old"] + "/same.md"}}}
    streams = ScopedStreams(lambda session: session == "native-new", retained.workspace_root)
    assert streams.admit(frame) is False
    permitted = await dsh_web._scope_workspace_watch_frame(f.user, retained, frame)
    assert permitted["payload"]["args"]["path"] == retained.workspace_root + "/.folder-files/.conversation-files/old/same.md"
    assert streams.admit(permitted) is True
    with f.db() as db:
        db.query(Chat).filter(Chat.id == "old").update({Chat.folder_id: None})
        db.commit()
    assert await dsh_web._scope_workspace_watch_frame(f.user, retained, frame) is None
    assert retained.workspace_root == f.root


@pytest.mark.asyncio
async def test_unmaterialized_folder_draft_sees_existing_sources_without_creating_chat(folder_database):
    f = folder_database
    draft_id = "draft-" + "a" * 32
    draft = dsh_web.DshChatContext(chat_id=draft_id, chat=SimpleNamespace(folder_id="work", user_id=f.user.id),
        session=SimpleNamespace(user_id=f.user.id, chat_id=None, harness_session_id="native-draft",
            context_state={"workspace_root": f.root, "workspace_folder_id": "work"}))
    scope = await dsh_web._current_folder_file_scope(f.user, draft)
    assert scope.root == f.root
    assert {source.chat_id for source in scope.sources} == {"old", "second"}
    with f.db() as db:
        assert db.query(Chat).filter(Chat.id == draft_id).first() is None
    with f.db() as db:
        db.query(Chat).filter(Chat.id == "new").update({Chat.folder_id: None})
        db.commit()
    # A persisted explicit move-out never falls back to an old native state.
    assert agent_files.shared_folder_workspace_scope(f.user, "new", draft_folder_id="work") is None


def test_chat_move_updates_only_folder_metadata_atomically_and_preserves_native_history(folder_database):
    f = folder_database
    with f.db() as db:
        session = db.query(AgentSession).filter(AgentSession.chat_id == "old").one()
        original = dict(session.context_state)
        original_native = session.harness_session_id
        moved = Chats.update_chat_folder_id_by_id_and_user_id("old", f.user.id, None, db=db)
        assert moved is not None
        assert moved.folder_id is None
        db.refresh(session)
        assert session.harness_session_id == original_native
        assert session.context_state["workspace_root"] == original["workspace_root"]
        assert session.context_state["private_history"] == original["private_history"]
        assert session.context_state["workspace_folder_selected"] is True
        assert "workspace_folder_id" not in session.context_state
        assert dsh_web._stored_workspace_folder_id(dsh_web.DshChatContext("old", moved, session)) is None
        assert dsh_web._workspace_folder_id(dsh_web.DshChatContext("old", moved, session), []) is None
        assert Chats.update_chat_folder_id_by_id_and_user_id("old", "other", "work", db=db) is None
        assert db.query(Chat.folder_id).filter(Chat.id == "old").scalar() is None
