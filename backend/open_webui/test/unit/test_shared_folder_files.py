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

from open_webui.models.agents import AgentRun, AgentSession
from open_webui.models.chats import Chat, Chats
from open_webui.models.files import File
from open_webui.models.storage import StorageObject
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
    AgentRun.__table__.create(engine)
    File.__table__.create(engine)
    StorageObject.__table__.create(engine)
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
    prepare = AsyncMock(return_value=root)
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", prepare)
    folders = [SimpleNamespace(id="work", name="Project", parent_id=None, meta={"workspace_root": root})]
    monkeypatch.setattr(agent_files.Folders, "get_folders_by_user_id", lambda owner, **_kwargs: folders if owner == user.id else [])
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
    yield SimpleNamespace(user=user, root=root, roots=roots, db=database, queries=queries, prepare=prepare)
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
    # A folder scope is its physical root only; member chats add no virtual sources.
    assert not hasattr(a, "sources")
    assert all("chat.chat AS" not in sql and "agent_session.context_state AS" not in sql for sql in f.queries)
    with pytest.raises(HTTPException) as denied:
        agent_files._workspace_scope(SimpleNamespace(id="other"), None, folder_id="work")
    assert denied.value.status_code == 404


def test_trash_source_is_restricted_to_owned_current_conversations(folder_database):
    f = folder_database
    scope = agent_files._workspace_scope(f.user, None, folder_id="work")
    assert agent_files._trash_source_scope(scope, {"source_chat_id": "old"}).root == f.roots["old"]
    for chat_id in ("foreign", "outside", "legacy-anything"):
        with pytest.raises(HTTPException) as denied:
            agent_files._trash_source_scope(scope, {"source_chat_id": chat_id})
        assert denied.value.status_code == 404


def test_model_workspace_root_links_reuse_shared_and_member_path_resolution(folder_database):
    f = folder_database
    scope = agent_files.shared_folder_workspace_scope(f.user, "old")
    for root in [f.root, f.roots["old"]]:
        absolute = root + "/translation.tex"
        relative = absolute.removeprefix(dsh_web.AGENT_WORKSPACE_ROOT + "/")
        assert dsh_web._folder_resource_path(context(f, "old"), f.user, scope, relative) == (
            dsh_web._folder_resource_path(context(f, "old"), f.user, scope, absolute))
    assert dsh_web._folder_resource_path(context(f, "old"), f.user, scope,
        ".folders/unrelated/translation.tex") is None


@pytest.mark.asyncio
async def test_branch_moves_preserve_private_copy_without_importing_shared_folders(folder_database, monkeypatch):
    from open_webui.routers import chats as chat_routes

    f = folder_database
    own = conversation_workspace_path(None, f.user.id, "old")
    parent = conversation_workspace_path(None, f.user.id, "parent")
    second = "/home/user/workspace/.folders/second"
    folders = [SimpleNamespace(id=folder_id, name=folder_id, parent_id=None, meta={"workspace_root": root})
        for folder_id, root in [("work", f.root), ("second", second)]]
    monkeypatch.setattr(agent_files.Folders, "get_folders_by_user_id", lambda _owner, **_kwargs: folders)
    monkeypatch.setattr(chat_routes.Folders, "get_folder_by_id_and_user_id", lambda *_args, **_kwargs: folders[0])
    monkeypatch.setattr(chat_routes, "_sync_chat_project_session", AsyncMock())
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", lambda *_args: {})
    prepare = AsyncMock(return_value={"supported": True})
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", prepare)
    # The private directory is empty, so joining a folder moves nothing.
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(return_value=({"entries": []}, 200)))
    with f.db() as db:
        chat = db.query(Chat).filter_by(id="old").one()
        chat.folder_id = None
        session = db.query(AgentSession).filter_by(chat_id="old").one()
        # This is a branch created before private-root metadata was introduced.
        session.context_state = {"workspace_root": parent, "workspace_folder_selected": True}
        db.commit()
        for folder_id in ["work", "second", None]:
            moved = await chat_routes.update_chat_folder_id_by_id("old",
                chat_routes.ChatFolderIdForm(folder_id=folder_id), request(), f.user, db)
            assert moved.folder_id == folder_id
            db.expire_all()
            state = db.query(AgentSession).filter_by(chat_id="old").one().context_state
            assert state["workspace_private_root"] == own
            assert parent not in state["workspace_roots"]
            if folder_id:
                # Its own directory stays readable for history links only.
                assert own in agent_files.shared_folder_workspace_scope(f.user, "old").history_roots
        assert agent_files._workspace_scope(f.user, None, chat_id="old").root == own
    assert prepare.await_count == 2


def move_routes(f, monkeypatch, folders):
    """Wire the real move route to the fixture database and in-memory folders."""
    from open_webui.routers import chats as chat_routes

    by_id = {folder.id: folder for folder in folders}
    monkeypatch.setattr(agent_files.Folders, "get_folders_by_user_id",
        lambda owner, **_kwargs: folders if owner == f.user.id else [])
    monkeypatch.setattr(chat_routes.Folders, "get_folder_by_id_and_user_id",
        lambda folder_id, owner, **_kwargs: by_id.get(folder_id) if owner == f.user.id else None)
    monkeypatch.setattr(chat_routes, "_sync_chat_project_session", AsyncMock())
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", lambda *_args: {})
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", AsyncMock(return_value={"supported": True}))
    # Private directories are empty here; test_chat_move_files covers file moves.
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(return_value=({"entries": []}, 200)))

    async def move(db, chat_id, folder_id):
        return await chat_routes.update_chat_folder_id_by_id(chat_id,
            chat_routes.ChatFolderIdForm(folder_id=folder_id), request(), f.user, db)

    return chat_routes, move


@pytest.mark.asyncio
async def test_repeated_moves_keep_one_history_entry_per_visited_root(folder_database, monkeypatch):
    f = folder_database
    second = "/home/user/workspace/.folders/second"
    folders = [SimpleNamespace(id=folder_id, name=folder_id, parent_id=None, meta={"workspace_root": root})
        for folder_id, root in [("work", f.root), ("second", second)]]
    _routes, move = move_routes(f, monkeypatch, folders)
    own = conversation_workspace_path(None, f.user.id, "old")
    with f.db() as db:
        lengths = []
        for _ in range(4):
            for folder_id in ["second", None, "work"]:
                assert (await move(db, "old", folder_id)).folder_id == folder_id
                db.expire_all()
                state = db.query(AgentSession).filter_by(chat_id="old").one().context_state
                lengths.append(len(state["workspace_roots"]))
        # Growth stops once every distinct root has been recorded.
        assert lengths[-3:] == lengths[3:6]
        assert set(state["workspace_roots"]) == {own, f.root, second}
        assert state["workspace_private_root"] == own
        assert state["workspace_folder_id"] == "work"


@pytest.mark.asyncio
async def test_move_merges_history_recorded_concurrently_and_skips_invalid_entries(folder_database, monkeypatch):
    f = folder_database
    _routes, move = move_routes(f, monkeypatch, [SimpleNamespace(id="work", name="work", parent_id=None,
        meta={"workspace_root": f.root})])
    released = "/home/user/workspace/.folders/released-meanwhile"
    original = Chats.update_chat_folder_id_by_id_and_user_id

    def racing(*args, **kwargs):
        # Another worker records a root after the route read the session.
        with f.db() as other:
            session = other.query(AgentSession).filter_by(chat_id="old").one()
            session.context_state = {**session.context_state,
                "workspace_roots": [released, "../../outside", None]}
            other.commit()
        return original(*args, **kwargs)

    monkeypatch.setattr(Chats, "update_chat_folder_id_by_id_and_user_id", racing)
    with f.db() as db:
        assert (await move(db, "old", None)).folder_id is None
        db.expire_all()
        state = db.query(AgentSession).filter_by(chat_id="old").one().context_state
    assert state["workspace_roots"] == [released, f.roots["old"], f.root]
    assert "workspace_folder_id" not in state


def test_move_reports_storage_failures_instead_of_a_missing_conversation(folder_database, monkeypatch):
    f = folder_database
    with f.db() as db:
        monkeypatch.setattr(db, "commit", Mock(side_effect=RuntimeError("database is unavailable")))
        with pytest.raises(RuntimeError, match="unavailable"):
            Chats.update_chat_folder_id_by_id_and_user_id("old", f.user.id, None, db=db)
        assert Chats.update_chat_folder_id_by_id_and_user_id("old", "other", None, db=db) is None


def test_move_never_replaces_an_assigned_private_root(folder_database):
    f = folder_database
    own = conversation_workspace_path(None, f.user.id, "branch")
    with f.db() as db:
        session = db.query(AgentSession).filter_by(chat_id="old").one()
        session.context_state = {**session.context_state, "workspace_private_root": own}
        db.commit()
        Chats.update_chat_folder_id_by_id_and_user_id("old", f.user.id, None, db=db,
            workspace_private_root=conversation_workspace_path(None, f.user.id, "old"))
        db.expire_all()
        assert db.query(AgentSession).filter_by(chat_id="old").one().context_state["workspace_private_root"] == own


@pytest.mark.asyncio
async def test_chat_can_leave_the_folder_of_a_deleted_project(folder_database, monkeypatch):
    f = folder_database
    project_root = "/home/user/workspace/.projects/9"
    folders = [SimpleNamespace(id="work", name="Deleted", parent_id=None,
        meta={"workspace_root": project_root, "workspace_project_id": 9})]
    _routes, move = move_routes(f, monkeypatch, folders)
    monkeypatch.setattr(agent_files.Projects, "get_project_by_id", lambda *_args, **_kwargs: None)
    with pytest.raises(HTTPException) as unavailable:
        agent_files._folder_workspace_scope(f.user, "work")
    assert unavailable.value.status_code == 404
    with f.db() as db:
        assert (await move(db, "old", None)).folder_id is None
        db.expire_all()
        state = db.query(AgentSession).filter_by(chat_id="old").one().context_state
    assert project_root in state["workspace_roots"]
    # Moving into the deleted project's folder is still refused.
    with f.db() as db, pytest.raises(HTTPException) as refused:
        await move(db, "second", "work")
    assert refused.value.status_code == 404


def test_project_chat_moved_out_of_its_folder_shows_the_directory_it_runs_in(folder_database):
    from open_webui.utils.agent_workspace import conversation_execution_root, project_workspace_path

    f = folder_database
    with f.db() as db:
        db.query(Chat).filter_by(id="new").update({"folder_id": None, "project_id": 4})
        session = db.query(AgentSession).filter_by(chat_id="new").one()
        session.context_state = {"workspace_root": project_workspace_path(4), "workspace_folder_selected": True}
        db.query(Chat).filter_by(id="second").update({"folder_id": None, "project_id": 4})
        db.query(AgentSession).filter_by(chat_id="second").one().context_state = {
            "workspace_root": project_workspace_path(4)}
        db.commit()
        state = session.context_state
    private = conversation_workspace_path(None, f.user.id, "new")
    assert conversation_execution_root(4, f.user.id, "new", state) == private
    # Deleting "this chat's" files must not reach the project's shared root.
    assert agent_files._workspace_scope(f.user, None, chat_id="new").root == private
    _, roots = agent_files._personal_file_sources(f.user.id)
    assert roots[private] == "new"
    # A project chat never filed elsewhere still runs in, and lists, the project.
    assert conversation_workspace_path(None, f.user.id, "second") not in roots


@pytest.mark.asyncio
async def test_cloning_a_shared_chat_never_files_it_in_the_owners_folder(monkeypatch):
    from open_webui.routers import chats as chat_routes
    from open_webui.utils import chat_sharing

    shared = SimpleNamespace(id="shared-id", user_id="shared-old", title="Notes", folder_id="owner-folder",
        pinned=False, meta={}, chat={"history": {"currentId": "m1", "messages": {}}})
    imported = []
    source = SimpleNamespace(id="old", user_id="owner", share_id=shared.id)
    monkeypatch.setattr(chat_routes.Chats, "get_chat_by_share_id", lambda *_args, **_kwargs: shared)
    monkeypatch.setattr(chat_routes.Chats, "get_chat_owner_id", lambda _: source.user_id)
    monkeypatch.setattr(chat_routes, "_owned_chat_context", lambda *_args: (source, None))

    async def clone(_request, _user, _share, _source, _session, folder_id):
        imported.append(folder_id)
        return SimpleNamespace(model_dump=lambda: {})

    monkeypatch.setattr(chat_sharing, "clone_shared_snapshot", clone)
    monkeypatch.setattr(chat_routes, "ChatResponse", lambda **_kwargs: "clone")
    owned = {("viewer-folder", "viewer")}
    monkeypatch.setattr(chat_routes.Folders, "get_folder_by_id_and_user_id",
        lambda folder_id, owner, **_kwargs: object() if (folder_id, owner) in owned else None)
    viewer = SimpleNamespace(id="viewer", role="user")
    assert await chat_routes.clone_shared_chat_by_id(shared.id, viewer, None) == "clone"
    assert imported[-1] is None
    shared.folder_id = "viewer-folder"
    await chat_routes.clone_shared_chat_by_id(shared.id, viewer, None)
    assert imported[-1] == "viewer-folder"


@pytest.mark.asyncio
async def test_folder_list_reads_only_physical_root_without_importing_legacy_files(folder_database, monkeypatch):
    f = folder_database
    calls = []

    async def proxy(proxied, owner, method):
        assert owner.id == f.user.id
        assert method == "files/list" and proxied.method == "GET"
        calls.append(proxied.query_params["directory"])
        return {"entries": [{"name": name, "type": "file", "size": 10}
            for name in ["same.md", "same (1).md", ".env", ".git", ".wangh", ".dsh", ".cache"]]}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    monkeypatch.setattr(agent_files, "_stored_file_sources", lambda *_args: {})
    scope = agent_files._workspace_scope(f.user, None, chat_id="new")
    listing = await agent_files.list_workspace_directory(request(), f.user, ".", scope)
    assert calls == [f.root]
    # Only the folder's physical files; no synthetic "Conversation files" entry.
    assert {entry["name"] for entry in listing["entries"]} == {"same.md", "same (1).md", ".env", ".git"}
    assert next(entry for entry in listing["entries"] if entry["name"] == "same.md")["absolute_path"] == f.root + "/same.md"
    assert not any(entry.get("read_only") for entry in listing["entries"])
    assert calls == [f.root]
    f.prepare.assert_not_called()


@pytest.mark.asyncio
async def test_native_folder_views_keep_cwd_and_return_the_same_physical_files(folder_database, monkeypatch):
    f = folder_database
    captured = []

    async def listing(_request, _user, path, scope):
        captured.append((path, scope.root))
        return {"path": path, "entries": [{"name": "same.md", "type": "workspace_file",
            "path": "same.md", "absolute_path": f.root + "/same.md", "size": 10}]}

    monkeypatch.setattr(dsh_web, "list_workspace_directory", listing)
    old, new = context(f, "old"), context(f, "new")
    a = result(await dsh_web._proxy_workspace_resource(request(), f.user, old, envelope("list", old.workspace_root)))
    b = result(await dsh_web._proxy_workspace_resource(request(), f.user, new, envelope("list", new.workspace_root)))
    assert a == b
    assert a["value"]["entries"][0]["path"] == ".folder-files/same.md"
    assert a["value"]["entries"][0]["absolute_path"] == f.root + "/same.md"
    assert a["value"]["entries"][0]["type"] == "file"
    assert captured == [(".", f.root), (".", f.root)]
    assert old.workspace_root == f.roots["old"] and new.workspace_root == f.root


@pytest.mark.asyncio
async def test_native_post_list_is_bodyless_get_and_uses_native_file_kind(folder_database, monkeypatch):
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
    assert {item["name"] for item in entries} == {"same.md"}
    path = retained.workspace_root + "/.folder-files/nested"
    child = result(await asyncio.wait_for(dsh_web._proxy_http(
        native_request(path), "api/workspaceFiles/list", f.user, context=retained), 1))
    assert child["value"]["entries"][0]["type"] == "file"
    assert child["value"]["entries"][0]["path"] == ".folder-files/nested/same.md"
    assert child["value"]["entries"][0]["absolute_path"] == f.root + "/nested/same.md"
    assert receives == [1, 1]
    assert executor_reads == [f.root, f.root + "/nested"]


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_status", [404, 405])
async def test_personal_directory_batch_falls_back_to_bodyless_get(folder_database, monkeypatch, batch_status):
    f = folder_database
    reads = []

    async def proxy(proxied, _owner, method):
        if method == "files/list/batch":
            assert proxied.method == "POST"
            assert (await proxied.json())["directories"] == [f.root, f.roots["old"]]
            raise HTTPException(batch_status, "Older executor has no batch reader")
        assert method == "files/list" and proxied.method == "GET"
        assert await proxied.body() == b"" and "content-length" not in proxied.headers
        reads.append(proxied.query_params["directory"])
        return {"entries": []}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    directories = [(agent_files.WorkspaceScope(f.user.id, None, None, root), ".")
        for root in [f.root, f.roots["old"]]]
    listings = await agent_files._list_many(request(), f.user, directories)
    assert set(listings) == set(reads) == {f.root, f.roots["old"]}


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
async def test_member_history_link_opens_a_file_after_its_move_into_the_folder(folder_database, monkeypatch):
    f = folder_database
    retained = context(f, "new")
    original = f.roots["old"] + "/same.md"
    incoming = json.dumps({"type": "client-request", "rpcId": "read", "method": "workspaceFiles/stat",
        "payload": {"args": {"workspaceFileScopeId": "native-new", "path": original}}}).encode()

    async def receive():
        return {"type": "http.request", "body": incoming, "more_body": False}

    def carrier():
        return Request({"type": "http", "method": "POST", "path": "/api/workspaceFiles/stat",
            "query_string": b"", "headers": []}, receive)

    upstream = SimpleNamespace(status=200, headers={"content-length": "10", "etag": '"version"'}, release=Mock())
    opening = AsyncMock(return_value=upstream)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opening)
    # Another chat's private directory is not part of this chat's folder view.
    refused = result(await dsh_web._proxy_http(carrier(), "api/workspaceFiles/stat", f.user, context=retained))
    assert refused["ok"] is False
    opening.assert_not_awaited()
    with f.db() as db:
        session = db.query(AgentSession).filter_by(chat_id="old").one()
        session.context_state = {**session.context_state, "workspace_moves": [
            {"from": original, "to": f.root + "/same (2).md", "root": f.root}]}
        db.commit()
    # Once the file moved into the shared root, a copied link opens it there.
    response = result(await dsh_web._proxy_http(carrier(), "api/workspaceFiles/stat", f.user, context=retained))
    assert response["ok"] is True
    assert opening.call_args.args[3] == f.root + "/same (2).md"
    assert opening.call_args.kwargs["workspace_root"] == f.root


@pytest.mark.asyncio
async def test_unmaterialized_folder_draft_sees_existing_sources_without_creating_chat(folder_database):
    f = folder_database
    draft_id = "draft-" + "a" * 32
    draft = dsh_web.DshChatContext(chat_id=draft_id, chat=SimpleNamespace(folder_id="work", user_id=f.user.id),
        session=SimpleNamespace(user_id=f.user.id, chat_id=None, harness_session_id="native-draft",
            context_state={"workspace_root": f.root, "workspace_folder_id": "work"}))
    scope = await dsh_web._current_folder_file_scope(f.user, draft)
    assert scope.root == f.root
    # A draft has no earlier roots of its own.
    assert scope.history_roots == ()
    with f.db() as db:
        assert db.query(Chat).filter(Chat.id == draft_id).first() is None
    with f.db() as db:
        db.query(Chat).filter(Chat.id == "new").update({Chat.folder_id: None})
        db.commit()
    # A persisted explicit move-out never falls back to an old native state.
    assert agent_files.shared_folder_workspace_scope(f.user, "new", draft_folder_id="work") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("native_created", [False, True])
async def test_draft_folder_changes_keep_native_identity_and_route_files_uploads_and_tools(folder_database, monkeypatch, native_created):
    import time

    f = folder_database
    folders = agent_files.Folders.get_folders_by_user_id(f.user.id)
    second_root = "/home/user/workspace/.folders/second-folder"
    folders.append(SimpleNamespace(id="second-folder", name="Second", parent_id=None,
        meta={"workspace_root": second_root}))
    monkeypatch.setattr(dsh_web.Folders, "get_folder_by_id_and_user_id",
        lambda folder_id, owner: next((folder for folder in folders if folder.id == folder_id), None)
        if owner == f.user.id else None)
    def create_folder(owner, form, *, parent_id=None):
        assert owner == f.user.id and parent_id == "second-folder"
        created = SimpleNamespace(id="created-folder", name=form.name, parent_id=parent_id, meta={})
        folders.append(created)
        return created
    monkeypatch.setattr(dsh_web.Folders, "insert_new_folder", create_folder)
    draft_id = "draft-" + "d" * 32
    settings = {"session_id": "native-draft", "values": {
        "permissions": {"currentValue": "read-only"},
        "modelSelection": {"next": {"model": "chosen-model", "reasoningEffort": "high"}},
        "enabledTools": {"tools": ["read"]}, "plan": {"active": True},
    }}
    state = {"model_id": "chosen-model", "protocol": "responses", "project_id": None,
        "workspace_folder_id": "work", "workspace_root": f.root,
        "harness_session_id": "native-draft", "agent_mode": "standard", "agent_preset": "standard",
        "workspace_initialization": settings, "updated_at": time.time()}
    if native_created:
        state["native_harness_session_id"] = "native-draft"
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(f.user.id, draft_id): state})
    monkeypatch.setattr(dsh_web, "_draft_materialization_locks", {})
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})
    retained = dsh_web._ephemeral_draft_context(f.user, draft_id, None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda *_a: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_a: None)
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_a: False)
    monkeypatch.setattr(dsh_web, "_embedded_model_directory_scope", lambda *_a: {"cache_key": "owner", "cache_revision": "models"})
    monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(side_effect=AssertionError("folder filing must not contact native DSH")))
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "ensure_sufficient_credit", lambda *_a, **_k: None)
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_a: None)
    monkeypatch.setattr(dsh_web, "_model_for_chat", lambda *_a: ("chosen-model", {}))
    monkeypatch.setattr(dsh_web, "_commit_native_prompt_files", AsyncMock(side_effect=lambda _r, _u, _c, _s, content, **_kwargs: content))
    monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", AsyncMock(side_effect=lambda context, *_a: context))
    monkeypatch.setattr(dsh_web, "_wait_for_prompt_admission", AsyncMock(return_value=dsh_web._rpc_ok("prompt", {})))
    admitted = Mock(return_value=(SimpleNamespace(id="run"), False))
    monkeypatch.setattr(dsh_web, "prepare_agent_run", admitted)

    async def prepare(_request, _owner, current, *, scope=None):
        scope = scope or await dsh_web._current_folder_file_scope(f.user, current)
        return scope.root if scope else conversation_workspace_path(None, f.user.id, draft_id)

    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", prepare)
    async def listing(_request, _owner, path, scope):
        return {"entries": [{"name": "same.md", "type": "workspace_file", "path": "same.md",
            "absolute_path": scope.root + "/same.md"}]}

    monkeypatch.setattr(dsh_web, "list_workspace_directory", listing)
    private_listing = AsyncMock(return_value=dsh_web._rpc_ok("list", {
        "entries": [{"name": "same.md", "kind": "file"}], "truncated": False}))
    monkeypatch.setattr(dsh_web, "_proxy_executor_host_rpc", private_listing)
    opening = AsyncMock(return_value=SimpleNamespace(status=200,
        headers={"content-length": "10", "etag": '"version"'}, release=Mock()))
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opening)
    upload = AsyncMock(side_effect=lambda *_a, **_k: {"path": "new.md", "size": 10})
    monkeypatch.setattr(dsh_web, "upload_to_workspace", upload)

    for body, root in [({"createFolder": {"name": "Created", "parentId": "second-folder"}}, second_root + "/Created"),
        ({"folderId": "second-folder"}, second_root), ({"folderId": "work"}, f.root),
        ({"folderId": None}, conversation_workspace_path(None, f.user.id, draft_id))]:
        binding = await dsh_web.bind_dsh_chat_workspace(
            SimpleNamespace(json=AsyncMock(return_value=body)), draft_id, f.user)
        current = dsh_web._ephemeral_draft_context(f.user, draft_id, None)
        tree = result(await dsh_web._proxy_workspace_resource(request(), f.user, retained,
            envelope("list", f.root)))
        assert tree["ok"] is True
        assert tree["value"]["entries"][0]["absolute_path"] == root + "/same.md"
        reading = result(await dsh_web._proxy_workspace_resource(request(), f.user, retained,
            envelope("stat", f.root + "/.folder-files/same.md")))
        assert reading["ok"] is True
        assert opening.call_args.args[3] == root + "/same.md"
        assert opening.call_args.kwargs["workspace_root"] == root
        if body.get("folderId", "selected") is None:
            count = opening.await_count
            original = result(await dsh_web._proxy_workspace_resource(request(), f.user, retained,
                envelope("stat", f.root + "/same.md")))
            assert original["ok"] is False
            assert original["error"]["code"] == "workspace-file/outside-workspace"
            assert opening.await_count == count
        uploaded = await dsh_web._upload_dsh_workspace_file(
            SimpleNamespace(query_params={}), f.user, retained)
        assert upload.call_args.args[3].root == root
        assert uploaded["absolute_path"] == root + "/new.md"
        assert (await dsh_web._terminal_execution_context(f.user, retained)).workspace_root == root
        prompt = {"type": "client-request", "rpcId": "prompt", "method": "session.prompt", "payload": {
            "sessionId": "native-draft", "requestId": "prompt", "mode": "queue", "content": [{"type": "text", "text": "hello"}]}}
        assert result(await dsh_web._handoff_scoped_prompt(SimpleNamespace(), f.user, retained, prompt))["ok"] is True
        assert admitted.call_args.kwargs["workspace_root"] == f.root
        assert admitted.call_args.kwargs["execution_workspace_root"] == root
        assert binding["sessionId"] == "native-draft" and binding["root"] == f.root
        assert state["workspace_initialization"] == settings
        assert state["model_id"] == "chosen-model" and state["agent_mode"] == "standard"
        assert state.get("native_harness_session_id") == ("native-draft" if native_created else None)
    assert private_listing.await_count == 1
    assert retained.session["context_state"].get("workspace_folder_id") == "work"
    assert retained.workspace_root == f.root and retained.harness_session_id == "native-draft"
    assert private_listing.call_args.args[2].workspace_root == conversation_workspace_path(None, f.user.id, draft_id)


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


@pytest.mark.asyncio
async def test_prepare_creates_folder_root_without_copying_conversation_files(folder_database, monkeypatch):
    f = folder_database
    scope = agent_files._workspace_scope(f.user, None, folder_id="work")
    scope = agent_files.WorkspaceScope(scope.user_id, None, None, scope.root, scope.folder_id, history_roots=(
        "/home/user/workspace/.folders/previous", "/home/user/workspace/.projects/3", f.roots["old"]))
    ready = AsyncMock()
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ready)
    proxy = AsyncMock(side_effect=AssertionError("conversation files must stay in their private workspaces"))
    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    prepared = await agent_files.ensure_shared_folder_workspace(request(), f.user, scope)
    ready.assert_awaited_once()
    assert prepared["supported"] is True
    assert prepared["imports"] == []
    proxy.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("unsupported", [404, 405])
async def test_prepare_surfaces_folder_root_creation_failure(folder_database, monkeypatch, unsupported):
    f = folder_database
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", AsyncMock(
        side_effect=HTTPException(unsupported, "Folder root is unavailable")))
    with pytest.raises(HTTPException) as error:
        await agent_files.prepare_folder_workspace(request(), folder_id="work", user=f.user)
    assert error.value.status_code == unsupported


@pytest.mark.asyncio
async def test_rest_stat_reads_only_the_folder_root_without_a_virtual_conversation_directory(folder_database, monkeypatch):
    f = folder_database
    calls = []

    async def proxy(proxied, _owner, method):
        calls.append((method, proxied.query_params.get("directory")))
        return {"entries": [{"name": "same.md", "type": "file", "size": 10}]}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    monkeypatch.setattr(agent_files, "_stored_file_sources", lambda *_args: {})
    entry = await agent_files.stat_workspace_file(request(), ".conversation-files/old/same.md",
        project_id=None, user=f.user, folder_id="work")
    # The former virtual name is an ordinary path inside the folder root now.
    assert calls == [("files/list", f.root + "/.conversation-files/old")]
    assert entry["absolute_path"] == f.root + "/.conversation-files/old/same.md"
    assert ".conversation-files" not in agent_files.PRIVATE_WORKSPACE_DIRECTORIES


@pytest.mark.asyncio
async def test_folder_upload_defaults_to_physical_root_but_personal_chat_keeps_private_destination(folder_database, monkeypatch):
    f = folder_database
    upload = AsyncMock(return_value={"name": "uploaded.txt"})
    monkeypatch.setattr(agent_files, "upload_to_workspace", upload)
    await agent_files.upload_workspace_file(request(), agent_files.DEFAULT_UPLOAD_DIRECTORY,
        project_id=None, user=f.user, folder_id="work")
    assert upload.call_args.args[2] == "." and upload.call_args.args[3].root == f.root
    with f.db() as db:
        db.query(Chat).filter(Chat.id == "old").update({Chat.folder_id: None})
        db.commit()
    await agent_files.upload_workspace_file(request(), agent_files.DEFAULT_UPLOAD_DIRECTORY,
        project_id=None, user=f.user, chat_id="old")
    assert upload.call_args.args[2] == agent_files.DEFAULT_UPLOAD_DIRECTORY
    assert upload.call_args.args[3].root == f.roots["old"]


@pytest.mark.asyncio
async def test_folder_mentions_list_canonical_files_with_native_file_kind(folder_database, monkeypatch):
    f = folder_database
    retained = context(f, "old")
    scope = agent_files._workspace_scope(f.user, None, folder_id="work")
    listing = AsyncMock(return_value={"entries": [{"name": "same.md", "absolute_path": f.root + "/same.md",
        "type": "workspace_file"}]})
    monkeypatch.setattr(dsh_web, "list_workspace_directory", listing)
    response = result(await dsh_web._shared_folder_file_references(request(), f.user, retained,
        {"rpcId": "mentions"}, scope, "", "", "", True, False))
    assert response["value"] == [{"path": f.root + "/same.md", "kind": "file", "label": "same.md"}]
    assert listing.call_args.args[2] == "." and listing.call_args.args[3].root == f.root
    f.prepare.assert_awaited_once_with(listing.call_args.args[0], f.user, retained, scope=scope)


@pytest.mark.asyncio
async def test_folder_mentions_search_only_the_shared_folder_root(folder_database, monkeypatch):
    f = folder_database
    retained = context(f, "old")
    scope = agent_files._workspace_scope(f.user, None, folder_id="work")
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=SimpleNamespace()))
    searched = []

    async def terminal(_target, method, path, _terminal_id, **kwargs):
        assert method == "GET" and path == "files/search"
        searched.append(kwargs["query"]["path"])
        values = [{"path": f.root + "/" + path, "type": "file"}
            for path in ["same.md", ".env", ".git/config", ".wangh/source.json", "nested/.cache/cache.txt"]]
        values.append({"path": f.roots["old"] + "/not-shared.md", "type": "file"})
        return 200, json.dumps({"results": values}).encode()

    async def retry(_request, _user, _context, target, operation):
        code, body = await operation(target)
        return target, code, body

    monkeypatch.setattr(dsh_web, "_terminal_http", terminal)
    monkeypatch.setattr(dsh_web, "_executor_workspace_read_with_route_retry", retry)
    response = result(await dsh_web._shared_folder_file_references(request(), f.user, retained,
        {"rpcId": "mentions"}, scope, ".", "", "", False, False))
    # Member chats' private directories are not folder files.
    assert searched == [f.root]
    assert response["value"] == [{"path": f.root + "/" + path, "kind": "file", "label": path}
        for path in ["same.md", ".env", ".git/config"]]
    assert f.prepare.await_count == 1


@pytest.mark.asyncio
async def test_unauthorized_mention_directory_does_not_prepare_or_list(folder_database, monkeypatch):
    f = folder_database
    listing = AsyncMock()
    monkeypatch.setattr(dsh_web, "list_workspace_directory", listing)
    scope = agent_files._workspace_scope(f.user, None, folder_id="work")
    response = result(await dsh_web._shared_folder_file_references(request(), f.user, context(f, "old"),
        {"rpcId": "mentions"}, scope, "/etc/", "/etc", "", True, True))
    assert response["value"] == []
    f.prepare.assert_not_called()
    listing.assert_not_called()


@pytest.mark.asyncio
async def test_standalone_prepare_does_not_copy_or_rebind_conversation_files(folder_database, monkeypatch):
    f = folder_database
    root_ready = AsyncMock()
    proxy = AsyncMock(side_effect=AssertionError("prepare must not copy private files"))
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", root_ready)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    with f.db() as db:
        states = {chat_id: state for chat_id, state in db.query(AgentSession.chat_id, AgentSession.context_state)}
    prepared = await agent_files.prepare_folder_workspace(request(), folder_id="work", user=f.user)
    assert prepared["supported"] is True and prepared["root"] == f.root
    assert prepared["imports"] == []
    root_ready.assert_awaited_once()
    proxy.assert_not_awaited()
    with f.db() as db:
        assert {chat_id: state for chat_id, state in db.query(AgentSession.chat_id, AgentSession.context_state)} == states
        assert db.query(Chat).count() == 5
    with pytest.raises(HTTPException) as denied:
        await agent_files.prepare_folder_workspace(request(), folder_id="work", user=SimpleNamespace(id="other"))
    assert denied.value.status_code == 404


@pytest.mark.asyncio
async def test_standalone_prepare_reports_retryable_failure_instead_of_empty_files(folder_database, monkeypatch):
    f = folder_database
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", AsyncMock(return_value={
        "root": f.root, "supported": False, "imports": []}))
    with pytest.raises(HTTPException) as unavailable:
        await agent_files.prepare_folder_workspace(request(), folder_id="work", user=f.user)
    assert unavailable.value.status_code == 503
    assert "try again" in unavailable.value.detail


def test_chat_moved_out_of_a_folder_shows_its_own_directory_not_the_folder(folder_database):
    f = folder_database
    with f.db() as db:
        db.query(Chat).filter_by(id="new").update({"folder_id": None})
        session = db.query(AgentSession).filter_by(chat_id="new").one()
        session.context_state = {**session.context_state, "workspace_folder_selected": True}
        db.commit()
    f.queries.clear()
    scope = agent_files._workspace_scope(f.user, None, chat_id="new")
    # Deleting "this chat's" files must never reach the shared folder root.
    assert scope.root == conversation_workspace_path(None, "owner", "new") != f.root
    assert all("agent_session.context_state AS" not in sql for sql in f.queries)
    with pytest.raises(HTTPException):
        agent_files._workspace_scope(f.user, None, chat_id="foreign")


def test_personal_sources_list_the_directory_a_moved_out_chat_runs_in(folder_database):
    f = folder_database
    with f.db() as db:
        db.query(Chat).filter_by(id="new").update({"folder_id": None})
        session = db.query(AgentSession).filter_by(chat_id="new").one()
        session.context_state = {**session.context_state, "workspace_folder_selected": True}
        db.commit()
    _, roots = agent_files._personal_file_sources("owner")
    assert roots[conversation_workspace_path(None, "owner", "new")] == "new"
    assert f.root not in roots


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_id,query,shared_path", [
    ("new", "notes", "notes.md"),           # native cwd is the folder: relative, like standalone chats
    ("new", "/notes", None),                # an absolute query keeps absolute results
    ("old", "notes", None),                 # moved-in chat: only the absolute form resolves everywhere
])
async def test_folder_mentions_hide_internal_paths_when_the_address_still_resolves(
    folder_database, monkeypatch, chat_id, query, shared_path,
):
    f = folder_database
    scope = agent_files.shared_folder_workspace_scope(f.user, chat_id)
    results = {scope.root: [{"path": f"{scope.root}/notes.md", "type": "file"}]}

    async def read(_request, _user, _context, _target, call):
        return call(None)

    def search(_target, _method, _path, _terminal, *, query, **_kwargs):
        return None, 200, json.dumps({"results": results.get(query["path"], [])}).encode()

    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=None))
    monkeypatch.setattr(dsh_web, "_executor_workspace_read_with_route_retry", read)
    monkeypatch.setattr(dsh_web, "_terminal_http", search)
    monkeypatch.setattr(dsh_web, "_resolved_folder_resource_path", AsyncMock(return_value=object()))
    envelope = {"rpcId": "refs", "payload": {"args": {"query": query}}}
    response = await dsh_web._shared_folder_file_references(
        request(), f.user, context(f, chat_id), envelope, scope, query, "", query, False, False)
    values = result(response)["value"]
    paths = [item["path"] for item in values]
    assert paths[0] == (shared_path or f"{scope.root}/notes.md")
    # Absolute addresses carry the name Files shows instead of the internal path.
    assert values[0].get("label") == (None if shared_path else "notes.md")
    assert len(values) == 1


@pytest.mark.asyncio
async def test_deleting_a_folder_recycles_its_files_but_keeps_promoted_subfolders(folder_database, monkeypatch):
    f = folder_database
    child_root = f.root + "/Nested"
    folders = [SimpleNamespace(id="work", name="Project", parent_id=None, meta={"workspace_root": f.root}),
        SimpleNamespace(id="nested", name="Nested", parent_id=None, meta={"workspace_root": child_root})]
    monkeypatch.setattr(agent_files.Folders, "get_folders_by_user_id", lambda owner: folders if owner == f.user.id else [])
    listing = AsyncMock(return_value={"entries": [{"name": "report.md"}, {"name": "Nested"}, {"name": "../x"}]})
    monkeypatch.setattr(agent_files, "_list", listing)
    deleted = []

    async def delete(_request, *, path, purge, project_id, user, chat_id, folder_id):
        assert purge is False and folder_id == "work" and user is f.user
        deleted.append(path)

    monkeypatch.setattr(agent_files, "delete_workspace_entry", delete)
    assert await agent_files.trash_folder_workspace(request(), f.user, "work") == 1
    assert deleted == ["report.md"]
    assert listing.call_args.args[3].root == f.root
