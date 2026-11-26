"""Chat folder moves: which files move, which are shared, and how history links follow.

The executor is an in-memory tree behind ``agent_files._proxy_json``; the
database is SQLite. See wangh/deploy/audits/2026-11-06-chat-move-files.md.
"""

import json
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request
from starlette.websockets import WebSocket

from open_webui.models import chats as chat_models
from open_webui.models.agents import AgentRun, AgentSession
from open_webui.models.chats import Chat, Chats
from open_webui.models.folders import Folder
from open_webui.models.library_writing import WritingBlob, WritingProject, WritingRevision
from open_webui.routers import agent_files, dsh_web
from open_webui.utils import conversation_file_move as file_move
from open_webui.utils.agent_workspace import conversation_workspace_path, unique_entry_name

# The autouse conftest fixture disables background scheduling; keep the real one.
real_schedule = file_move.schedule_folder_file_migration

USER = SimpleNamespace(id="owner")
WORK = "/home/user/workspace/.folders/work"
OTHER = "/home/user/workspace/.folders/other"
PRIVATE_A = conversation_workspace_path(None, "owner", "a")
PRIVATE_B = conversation_workspace_path(None, "owner", "b")


def request():
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": []})


class FakeExecutor:
    """A tiny executor filesystem: absolute path -> size, ``None`` for directories."""

    def __init__(self, tree, *, quota=0):
        self.tree = dict(tree)
        self.quota = quota
        self.calls = []
        self.fail_move = None  # name -> HTTPException raised by files/move

    def _children(self, directory):
        prefix = directory.rstrip("/") + "/"
        return sorted({path[len(prefix):].split("/")[0] for path in self.tree if path.startswith(prefix)})

    def _metered(self, path):
        return "/.folders/" in path or "/.projects/" in path

    def _size(self, root):
        return sum(size or 0 for path, size in self.tree.items() if path == root or path.startswith(root + "/"))

    async def __call__(self, proxied, _user, method):
        self.calls.append(method)
        if method == "files/mkdir":
            path = (await proxied.json())["path"]
            self.tree.setdefault(path, None)
            return {"path": path}, 200
        if method == "files/list":
            directory = proxied.query_params["directory"]
            if directory not in self.tree:
                raise HTTPException(404, "Directory not found")
            entries = []
            for name in self._children(directory):
                size = self.tree[f"{directory}/{name}"]
                entries.append({"name": name, "type": "directory" if size is None else "file", "size": size or 0})
            return {"entries": entries}, 200
        if method == "workspace/storage":
            root = proxied.query_params["root"]
            metered = self._metered(root)
            used = sum(size or 0 for path, size in self.tree.items() if self._metered(path))
            return {"quota_bytes": self.quota if metered else 0, "quota_used_bytes": used if metered else 0,
                "used_bytes": self._size(root), "trash": [],
                "directories": {name: self._size(f"{root}/{name}") for name in self._children(root)
                    if self.tree.get(f"{root}/{name}", 0) is None}}, 200
        if method == "files/move":
            body = await proxied.json()
            source, destination = body["source"], body["destination"]
            name = source.rsplit("/", 1)[1]
            if self.fail_move and name in self.fail_move:
                raise self.fail_move[name]
            if source not in self.tree:
                raise HTTPException(404, "Source path not found")
            if destination in self.tree:
                raise HTTPException(409, "Destination already exists")
            if self.quota and self._metered(destination) and not self._metered(source):
                used = sum(size or 0 for path, size in self.tree.items() if self._metered(path))
                if used + self._size(source) > self.quota:
                    raise HTTPException(413, "Harness workspace quota exceeded")
            for path in [path for path in self.tree if path == source or path.startswith(source + "/")]:
                self.tree[destination + path[len(source):]] = self.tree.pop(path)
            return {"source": source, "destination": destination}, 200
        raise AssertionError(f"unexpected executor call {method}")


@pytest.fixture
def moving(monkeypatch):
    from open_webui.models.files import File
    from open_webui.routers import chats as chat_routes

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for table in (Chat, AgentSession, AgentRun, File, Folder, WritingProject, WritingBlob, WritingRevision):
        table.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def database():
        with sessions() as db:
            yield db

    monkeypatch.setattr(agent_files, "get_db", database)
    monkeypatch.setattr(chat_models, "get_db_context", lambda db=None: nullcontext(db) if db is not None else database())
    folders = [SimpleNamespace(id=folder_id, name=folder_id, parent_id=None, meta={"workspace_root": root})
        for folder_id, root in [("work", WORK), ("other", OTHER)]]
    by_id = {folder.id: folder for folder in folders}
    monkeypatch.setattr(agent_files.Folders, "get_folders_by_user_id",
        lambda owner, **_kwargs: folders if owner == USER.id else [])
    monkeypatch.setattr(chat_routes.Folders, "get_folder_by_id_and_user_id",
        lambda folder_id, owner, **_kwargs: by_id.get(folder_id) if owner == USER.id else None)
    monkeypatch.setattr(chat_routes, "_sync_chat_project_session", AsyncMock())
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", lambda *_args: {})
    monkeypatch.setattr(agent_files, "_workspace_roots_ready", set())
    monkeypatch.setattr(agent_files, "_stored_file_sources", lambda *_args: {})
    relocated = Mock()
    monkeypatch.setattr(agent_files, "move_file_locations", relocated)
    executor = FakeExecutor({
        WORK: None, WORK + "/report.pdf": 5, WORK + "/data": None, WORK + "/data/old.csv": 1,
        PRIVATE_A: None, PRIVATE_A + "/report.pdf": 7, PRIVATE_A + "/data": None, PRIVATE_A + "/data/new.csv": 2,
        PRIVATE_A + "/notes.md": 3, PRIVATE_A + "/.attachments": None, PRIVATE_A + "/.attachments/paste.txt": 4,
        PRIVATE_A + "/.wangh": None, PRIVATE_A + "/.wangh/state.json": 9,
    })
    monkeypatch.setattr(agent_files, "_proxy_json", executor)
    with database() as db:
        for chat_id, folder_id in [("a", None), ("b", "work")]:
            db.add(Chat(id=chat_id, user_id=USER.id, title=chat_id, folder_id=folder_id, archived=False,
                chat={"history": {"messages": {"m": {"content": f"see {PRIVATE_A}/report.pdf"}}}},
                meta={}, created_at=1, updated_at=1))
            db.add(AgentSession(id=f"s-{chat_id}", user_id=USER.id, chat_id=chat_id,
                harness_session_id=f"native-{chat_id}", model_id="m", protocol="p", created_at=1, updated_at=1,
                context_state={"workspace_root": conversation_workspace_path(None, USER.id, chat_id)}))
        db.commit()

    async def move(chat_id, folder_id):
        with database() as db:
            return await chat_routes.update_chat_folder_id_by_id(chat_id,
                chat_routes.ChatFolderIdForm(folder_id=folder_id), request(), USER, db)

    def state(chat_id):
        with database() as db:
            return db.query(AgentSession).filter_by(chat_id=chat_id).one().context_state

    def folder_of(chat_id):
        with database() as db:
            return db.get(Chat, chat_id).folder_id

    yield SimpleNamespace(db=database, executor=executor, move=move, state=state, folder_of=folder_of,
        relocated=relocated)
    engine.dispose()


def test_collision_names_keep_the_extension():
    assert unique_entry_name("new.md", {"other.md"}) == "new.md"
    assert unique_entry_name("report.pdf", {"report.pdf"}) == "report (2).pdf"
    assert unique_entry_name("report.pdf", {"report.pdf", "report (2).pdf"}) == "report (3).pdf"
    assert unique_entry_name("data", {"data"}) == "data (2)"
    assert unique_entry_name(".env", {".env"}) == ".env (2)"


@pytest.mark.asyncio
async def test_default_to_folder_moves_every_entry_and_renames_collisions(moving):
    moved = await moving.move("a", "work")
    assert moved.folder_id == "work"
    tree = moving.executor.tree
    # Merged into the folder root; existing folder files are untouched.
    assert tree[WORK + "/report.pdf"] == 5 and tree[WORK + "/report (2).pdf"] == 7
    assert tree[WORK + "/data/old.csv"] == 1 and tree[WORK + "/data (2)/new.csv"] == 2
    assert tree[WORK + "/notes.md"] == 3
    # Chat attachments join the folder's uploads, which live in its root.
    assert tree[WORK + "/paste.txt"] == 4
    # Only private metadata stays; the chat dir is otherwise empty.
    assert sorted(path for path in tree if path.startswith(PRIVATE_A + "/")) == [
        PRIVATE_A + "/.attachments", PRIVATE_A + "/.wangh", PRIVATE_A + "/.wangh/state.json"]
    state = moving.state("a")
    assert {(item["from"], item["to"]) for item in state["workspace_moves"]} == {
        (PRIVATE_A + "/report.pdf", WORK + "/report (2).pdf"), (PRIVATE_A + "/data", WORK + "/data (2)"),
        (PRIVATE_A + "/notes.md", WORK + "/notes.md"), (PRIVATE_A + "/.attachments/paste.txt", WORK + "/paste.txt")}
    assert state["workspace_files_migrated"] is True and "workspace_files_move_lease" not in state
    assert state["workspace_folder_id"] == "work" and state["workspace_private_root"] == PRIVATE_A
    # FileRecord metadata follows each physical move.
    assert {call.args[2:] for call in moving.relocated.call_args_list} == {
        ("report.pdf", WORK, "report (2).pdf"), ("data", WORK, "data (2)"), ("notes.md", WORK, "notes.md"),
        (".attachments/paste.txt", WORK, "paste.txt")}
    # Released history is never rewritten.
    with moving.db() as db:
        assert db.get(Chat, "a").chat["history"]["messages"]["m"]["content"] == f"see {PRIVATE_A}/report.pdf"
    # The chat now runs in the folder root, like every other chat in it.
    assert agent_files._workspace_scope(USER, None, chat_id="a").root == WORK


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["other", None])
async def test_leaving_a_folder_moves_nothing(moving, target):
    moving.executor.tree.update({WORK + "/shared.md": 1, OTHER: None})
    before = dict(moving.executor.tree)
    moved = await moving.move("b", target)
    assert moved.folder_id == target
    # Folder files belong to the folder; they are neither moved nor copied.
    assert moving.executor.tree == before
    assert "files/move" not in moving.executor.calls
    state = moving.state("b")
    assert WORK in state["workspace_roots"]
    if target is None:
        # The chat gets its own (here empty) directory back.
        assert agent_files._workspace_scope(USER, None, chat_id="b").root == PRIVATE_B
    else:
        assert agent_files._workspace_scope(USER, None, chat_id="b").root == OTHER


@pytest.mark.asyncio
async def test_a_running_turn_blocks_the_move(moving):
    with moving.db() as db:
        db.add(AgentRun(id="run", user_id=USER.id, chat_id="a", session_id="s-a", status="running",
            harness_session_id="native-a", message_id="msg", model_id="m", protocol="p",
            request_payload="{}", task_id="task", created_at=1, updated_at=1))
        db.commit()
    with pytest.raises(HTTPException) as busy:
        await moving.move("a", "work")
    assert busy.value.status_code == 409 and "still replying" in busy.value.detail
    assert moving.folder_of("a") is None
    assert moving.executor.calls == []


@pytest.mark.asyncio
async def test_quota_check_refuses_before_moving_anything(moving):
    moving.executor.quota = 10  # The folder already uses 6 bytes; the chat brings 16.
    with pytest.raises(HTTPException) as full:
        await moving.move("a", "work")
    assert full.value.status_code == 413 and "Not enough folder storage" in full.value.detail
    assert moving.folder_of("a") is None
    assert "files/move" not in moving.executor.calls
    assert "workspace_moves" not in moving.state("a")
    assert "workspace_files_move_lease" not in moving.state("a")


@pytest.mark.asyncio
async def test_failed_move_keeps_membership_and_a_retry_moves_only_what_is_left(moving):
    moving.executor.fail_move = {"report.pdf": HTTPException(413, "Harness workspace quota exceeded")}
    with pytest.raises(HTTPException) as full:
        await moving.move("a", "work")
    assert full.value.status_code == 413 and "report.pdf" in full.value.detail
    assert moving.folder_of("a") is None
    # Entries moved before the failure are recorded so their links still work.
    partial = {item["from"] for item in moving.state("a")["workspace_moves"]}
    assert partial and PRIVATE_A + "/report.pdf" not in partial
    assert moving.state("a").get("workspace_files_migrated") is not True
    first_moves = moving.executor.calls.count("files/move")
    moving.executor.fail_move = None
    moved = await moving.move("a", "work")
    assert moved.folder_id == "work"
    # Already moved entries are gone from the chat dir and are not moved twice.
    assert moving.executor.calls.count("files/move") - first_moves == 4 - len(partial)
    assert moving.executor.tree[WORK + "/report (2).pdf"] == 7
    assert len(moving.state("a")["workspace_moves"]) == 4
    assert moving.state("a")["workspace_files_migrated"] is True


@pytest.mark.asyncio
async def test_a_background_move_of_the_same_chat_holds_the_lease(moving):
    assert file_move.claim_file_move(USER.id, "a", "worker-2") == "claimed"
    with pytest.raises(HTTPException) as busy:
        await moving.move("a", "work")
    assert busy.value.status_code == 409
    assert moving.folder_of("a") is None and "files/move" not in moving.executor.calls


def _context(moving, chat_id, folder_id):
    with moving.db() as db:
        session = db.query(AgentSession).filter_by(chat_id=chat_id).one()
    return dsh_web.DshChatContext(chat_id=chat_id,
        chat=SimpleNamespace(user_id=USER.id, folder_id=folder_id, chat={}), session=session)


@pytest.mark.asyncio
async def test_history_links_under_the_old_chat_dir_open_the_moved_files(moving):
    await moving.move("a", "work")
    context = _context(moving, "a", "work")
    scope = agent_files.shared_folder_workspace_scope(USER, "a")
    resource = dsh_web._folder_resource_path(context, USER, scope, PRIVATE_A + "/report.pdf")
    assert (resource.path, resource.scope.root, resource.history) == (WORK + "/report (2).pdf", WORK, False)
    assert resource.view_path == ".folder-files/report (2).pdf"
    nested = dsh_web._folder_resource_path(context, USER, scope, PRIVATE_A + "/data/new.csv")
    assert nested.path == WORK + "/data (2)/new.csv"
    # Model links relative to the executor root resolve the same way.
    relative = (PRIVATE_A + "/notes.md").removeprefix("/home/user/workspace/")
    assert dsh_web._folder_resource_path(context, USER, scope, relative).path == WORK + "/notes.md"
    # A link copied into another member's history follows the same record.
    other = dsh_web._folder_resource_path(_context(moving, "b", "work"), USER,
        agent_files.shared_folder_workspace_scope(USER, "b"), PRIVATE_A + "/report.pdf")
    assert other.path == WORK + "/report (2).pdf" and other.history is False
    # Private metadata that stayed behind is still not readable.
    assert dsh_web._folder_resource_path(context, USER, scope, PRIVATE_A + "/.wangh/state.json") is None


@pytest.mark.asyncio
async def test_released_conversation_files_links_follow_the_moved_files(moving):
    await moving.move("a", "work")
    context = _context(moving, "b", "work")
    scope = agent_files.shared_folder_workspace_scope(USER, "b")
    # Pre-0.9 folder chats listed member chats under .conversation-files/<chat id>.
    for link in (".folder-files/.conversation-files/a/data/new.csv",
                 PRIVATE_B + "/.folder-files/.conversation-files/a/data/new.csv"):
        resource = dsh_web._folder_resource_path(context, USER, scope, link)
        assert (resource.path, resource.history) == (WORK + "/data (2)/new.csv", False)
    for link in (".folder-files/.conversation-files/a/missing.md", ".folder-files/.conversation-files/zz/x.md",
                 ".folder-files/.conversation-files/a/.wangh/state.json"):
        assert dsh_web._folder_resource_path(context, USER, scope, link) is None


@pytest.mark.asyncio
async def test_after_leaving_the_folder_old_links_still_open_the_moved_files_read_only(moving, monkeypatch):
    await moving.move("a", "work")
    await moving.move("a", None)
    context = _context(moving, "a", None)
    resource = dsh_web._folder_resource_path(context, USER, None, PRIVATE_A + "/report.pdf")
    assert (resource.path, resource.scope.root, resource.history) == (WORK + "/report (2).pdf", WORK, True)
    # Only the moved entry is reachable, not the rest of the folder it went to.
    assert dsh_web._folder_resource_path(context, USER, None, WORK + "/report.pdf") is None
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(side_effect=AssertionError("read-only")))
    body = {"action": "rename", "path": PRIVATE_A + "/report.pdf", "name": "x.pdf"}
    with pytest.raises(HTTPException) as denied:
        await dsh_web.change_dsh_chat_workspace_entry(
            agent_files._request_with(request(), method="POST", body=json.dumps(body).encode()), "a", USER)
    assert denied.value.status_code == 409


@pytest.mark.asyncio
async def test_folder_root_files_are_writable_and_no_entry_is_read_only(moving):
    await moving.move("a", "work")
    scope = agent_files._workspace_scope(USER, None, folder_id="work")
    listing = await agent_files.list_workspace_directory(request(), USER, ".", scope)
    names = {entry["name"] for entry in listing["entries"]}
    assert names == {"report.pdf", "report (2).pdf", "data", "data (2)", "notes.md", "paste.txt"}
    assert not any(entry.get("read_only") or entry.get("shared") for entry in listing["entries"])
    assert ".conversation-files" not in agent_files.PRIVATE_WORKSPACE_DIRECTORIES
    assert agent_files._mutable_workspace_path(scope, "report (2).pdf") == (scope, "report (2).pdf")
    assert not hasattr(agent_files, "CONVERSATION_FILES_DIRECTORY")


@pytest.fixture
def legacy(moving, monkeypatch):
    """Chat ``b`` was filed before 0.9: its files still sit in its private dir."""
    moving.executor.tree.update({PRIVATE_B: None, PRIVATE_B + "/old.md": 1, PRIVATE_B + "/report.pdf": 2})
    active = set()
    monkeypatch.setattr(file_move.Agents, "active_chat_ids", lambda chat_ids, **_kwargs: active & set(chat_ids))
    moving.active = active
    moving.migrate = lambda: file_move.migrate_folder_conversation_files(request(), USER, "work")
    return moving


def _set_state(moving, chat_id, **values):
    with moving.db() as db:
        session = db.query(AgentSession).filter_by(chat_id=chat_id).one()
        session.context_state = {**session.context_state, **values}
        db.commit()


@pytest.mark.asyncio
async def test_legacy_migration_moves_filed_chat_files_once(legacy):
    assert await legacy.migrate() == {"migrated": 1, "moved": 2, "skipped": 0, "failed": 0}
    tree = legacy.executor.tree
    assert tree[WORK + "/old.md"] == 1 and tree[WORK + "/report (2).pdf"] == 2
    assert not any(path.startswith(PRIVATE_B + "/") for path in tree)
    assert legacy.state("b")["workspace_files_migrated"] is True
    moves = legacy.executor.calls.count("files/move")
    # Idempotent: a second pass (another worker, another listing) does nothing.
    assert await legacy.migrate() == {"migrated": 0, "moved": 0, "skipped": 0, "failed": 0}
    assert legacy.executor.calls.count("files/move") == moves


@pytest.mark.asyncio
@pytest.mark.parametrize("scheme", ["ws", "wss"])
async def test_background_migration_from_websocket_preserves_authenticated_scope(legacy, monkeypatch, scheme):
    import asyncio

    app = SimpleNamespace(state=SimpleNamespace())
    auth = object()
    state = {"tenant": USER.id}
    scope = {
        "type": "websocket", "scheme": scheme, "http_version": "1.1",
        "path": "/api/remote.mux", "root_path": "", "query_string": b"session=source",
        "headers": [(b"authorization", b"Bearer fixture-token"), (b"cookie", b"session=fixture"),
                    (b"x-session-id", b"native-fixture")],
        "app": app, "state": state, "auth": auth, "user": USER,
        "server": ("testserver", 443), "client": ("127.0.0.1", 1234), "subprotocols": [],
    }
    receive = AsyncMock(side_effect=AssertionError("File migration must not consume the WebSocket"))
    websocket = WebSocket(scope, receive, AsyncMock())
    original_scope = dict(scope)
    executor = legacy.executor

    async def proxy(proxied, user, endpoint):
        assert proxied.scope["type"] == "http"
        assert proxied.url.scheme == ("https" if scheme == "wss" else "http")
        assert proxied.method == ("POST" if endpoint in {"files/move", "files/mkdir"} else "GET")
        assert proxied.app is app and proxied.scope["state"] is state
        assert proxied.scope["auth"] is auth and proxied.scope["user"] is USER
        assert user is USER
        assert proxied.headers["authorization"] == "Bearer fixture-token"
        assert proxied.headers["cookie"] == "session=fixture"
        assert proxied.headers["x-session-id"] == "native-fixture"
        return await executor(proxied, user, endpoint)

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    monkeypatch.setattr(file_move, "_background", set())
    monkeypatch.setattr(file_move, "_running", set())
    monkeypatch.setattr(file_move, "_next_attempt", {})
    real_schedule(websocket, USER, "work")
    await asyncio.wait_for(asyncio.gather(*file_move._background), timeout=2)

    assert legacy.state("b")[file_move.MIGRATED_KEY] is True
    assert executor.calls.count("files/move") == 2
    assert websocket.scope == original_scope
    receive.assert_not_awaited()


@pytest.mark.asyncio
async def test_internal_http_upload_request_keeps_the_original_stream():
    receive = AsyncMock(side_effect=[
        {"type": "http.request", "body": b"first", "more_body": True},
        {"type": "http.request", "body": b"second", "more_body": False},
    ])
    upload = Request({
        "type": "http", "scheme": "https", "method": "POST", "path": "/files/upload",
        "server": ("testserver", 443),
        "query_string": b"old=value", "headers": [(b"content-type", b"multipart/form-data; boundary=fixture")],
    }, receive)

    proxied = agent_files._request_with(upload, query={"directory": WORK})

    assert proxied.receive is upload.receive
    assert proxied.method == "POST" and proxied.url.scheme == "https"
    assert proxied.headers["content-type"] == "multipart/form-data; boundary=fixture"
    assert proxied.query_params["directory"] == WORK
    assert await proxied.body() == b"firstsecond"
    assert receive.await_count == 2


@pytest.mark.asyncio
async def test_legacy_migration_waits_for_another_workers_lease(legacy):
    assert file_move.claim_file_move(USER.id, "b", "worker-2") == "claimed"
    assert await legacy.migrate() == {"migrated": 0, "moved": 0, "skipped": 1, "failed": 0}
    assert "files/move" not in legacy.executor.calls
    # A worker that died keeps the lease only until it expires.
    lease = legacy.state("b")[file_move.LEASE_KEY]
    _set_state(legacy, "b", **{file_move.LEASE_KEY: {**lease, "until": 0}})
    assert (await legacy.migrate())["moved"] == 2


@pytest.mark.asyncio
async def test_legacy_migration_skips_a_chat_with_a_running_turn(legacy):
    legacy.active.add("b")
    assert await legacy.migrate() == {"migrated": 0, "moved": 0, "skipped": 1, "failed": 0}
    assert legacy.state("b").get("workspace_files_migrated") is not True
    legacy.active.clear()
    assert (await legacy.migrate())["moved"] == 2


@pytest.mark.asyncio
async def test_legacy_migration_does_not_duplicate_files_an_older_import_copied(legacy):
    _set_state(legacy, "b", workspace_imported_root=WORK)
    assert await legacy.migrate() == {"migrated": 1, "moved": 0, "skipped": 0, "failed": 0}
    assert legacy.executor.tree[PRIVATE_B + "/old.md"] == 1 and WORK + "/old.md" not in legacy.executor.tree


@pytest.mark.asyncio
async def test_legacy_migration_failure_is_retried_later(legacy):
    legacy.executor.fail_move = {"old.md": HTTPException(503, "executor down")}
    assert (await legacy.migrate())["failed"] == 1
    assert legacy.state("b").get("workspace_files_migrated") is not True
    assert file_move.LEASE_KEY not in legacy.state("b")
    legacy.executor.fail_move = None
    assert (await legacy.migrate())["migrated"] == 1
    assert WORK + "/old.md" in legacy.executor.tree


@pytest.mark.asyncio
async def test_listing_starts_the_migration_at_most_once_a_minute(monkeypatch):
    import asyncio

    migrate = AsyncMock(return_value={"migrated": 0, "moved": 0, "skipped": 0, "failed": 0})
    monkeypatch.setattr(file_move, "migrate_folder_conversation_files", migrate)
    monkeypatch.setattr(file_move, "_running", set())
    monkeypatch.setattr(file_move, "_next_attempt", {})
    for _ in range(3):
        real_schedule(request(), USER, "work")
    real_schedule(request(), USER, None)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert migrate.await_count == 1
    file_move._next_attempt[(USER.id, "work")] = 0  # A minute later.
    real_schedule(request(), USER, "work")
    await asyncio.sleep(0)
    assert migrate.await_count == 2


def test_a_branch_never_moves_its_parents_directory(moving):
    with moving.db() as db:
        db.add(Chat(id="c", user_id=USER.id, title="c", folder_id="work", archived=False, chat={}, meta={},
            created_at=1, updated_at=1))
        db.add(AgentSession(id="s-c", user_id=USER.id, chat_id="c", harness_session_id="native-c",
            model_id="m", protocol="p", created_at=1, updated_at=1,
            context_state={"workspace_root": PRIVATE_A, "workspace_private_root": PRIVATE_A}))
        db.commit()
    # A pre-0.9 branch that inherited a's directory does not own it ...
    assert file_move.owned_private_root(USER.id, "c", moving.state("c")) is None
    # ... while a still does, because the branch is filed and runs in the folder.
    assert file_move.owned_private_root(USER.id, "a", moving.state("a")) == PRIVATE_A
    with moving.db() as db:
        db.get(Chat, "c").folder_id = None
        db.commit()
    # Once the branch runs in that directory too, neither chat moves it away.
    assert file_move.owned_private_root(USER.id, "a", moving.state("a")) is None
    # Only executor chat directories are ever moved.
    assert file_move.owned_private_root(USER.id, "a", {"workspace_private_root": WORK}) is None
