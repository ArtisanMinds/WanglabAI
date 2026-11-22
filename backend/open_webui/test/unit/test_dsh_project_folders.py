import asyncio
from types import SimpleNamespace
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from open_webui.routers import dsh_web


def _folder(folder_id: str, name: str, project_id=None, parent_id=None):
    meta = {} if project_id is None else {dsh_web._WANGH_PROJECT_FOLDER_KEY: project_id}
    return SimpleNamespace(id=folder_id, name=name, meta=meta, parent_id=parent_id)


def test_project_folder_never_adopts_a_user_folder(monkeypatch):
    user_folder = _folder("folder-user", "Research")
    created = []

    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [user_folder],
    )

    def insert(user_id, form):
        created.append((user_id, form))
        return _folder("folder-wangh", form.name, 7)

    monkeypatch.setattr(dsh_web.Folders, "insert_new_folder", insert)

    result = dsh_web._ensure_project_folder("user-a", 7, "Research")

    assert result.id == "folder-wangh"
    assert created[0][0] == "user-a"
    assert created[0][1].name == "Research (workspace)"
    assert created[0][1].meta == {"wanglab_project_id": 7}


def test_project_folder_reuses_only_its_marked_folder(monkeypatch):
    marked = _folder("folder-wangh", "Research", 7)
    calls = []
    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [marked],
    )
    monkeypatch.setattr(
        dsh_web.Folders,
        "insert_new_folder",
        lambda *_args: calls.append(True),
    )

    assert dsh_web._ensure_project_folder("user-a", 7, "Renamed") is marked
    assert calls == []


def test_directory_paths_follow_legacy_ancestry_and_keep_project_ownership():
    root = _folder("root", "Research", 7)
    child = _folder("child", "API", parent_id="root")
    nested = _folder("nested", "Release", parent_id="child")
    foreign_root = _folder("foreign", "Other", 8, parent_id="root")
    foreign_child = _folder("foreign-child", "Private", parent_id="foreign")

    paths = dsh_web.folder_workspace_bindings(
        [root, child, nested, foreign_root, foreign_child]
    )
    assert paths["root"].root == "/home/user/workspace/.projects/7"
    assert paths["child"].root == paths["root"].root + "/API"
    assert paths["nested"].root == paths["child"].root + "/Release"
    assert paths["foreign"].root == "/home/user/workspace/.projects/8"
    assert paths["foreign-child"].project_id == 8


def test_workspace_folder_selection_accepts_only_owned_descendants(monkeypatch):
    root = _folder("root", "Research", 7)
    child = _folder("child", "API", parent_id="root")
    foreign = _folder("foreign", "Other", 8)
    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [root, child, foreign],
    )

    selected, _, project_id = dsh_web._select_workspace_folder(
        "user-a", 7, "Research", "child"
    )
    assert selected == "child"
    assert project_id == 7
    with pytest.raises(ValueError, match="does not belong"):
        dsh_web._select_workspace_folder("user-a", 7, "Research", "foreign")


def test_native_folder_selection_infers_only_legacy_project_ancestry(monkeypatch):
    legacy_root = _folder("legacy", "Legacy", 7)
    legacy_child = _folder("legacy-child", "Notes", parent_id="legacy")
    ordinary = _folder("ordinary", "General")
    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [legacy_root, legacy_child, ordinary],
    )

    selected, _, project_id = dsh_web._select_workspace_folder(
        "user-a", None, None, "legacy-child"
    )
    assert selected == "legacy-child"
    assert project_id == 7

    selected, _, project_id = dsh_web._select_workspace_folder(
        "user-a", None, None, "ordinary"
    )
    assert selected == "ordinary"
    assert project_id is None


def test_workspace_payload_lists_native_folders_and_legacy_ownership(monkeypatch):
    root = _folder("folder-project", "Research", 7)
    child = _folder("folder-api", "API", parent_id=root.id)
    context = dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(user_id="user-a", folder_id=child.id, chat={}),
        session=SimpleNamespace(
            user_id="user-a",
            harness_session_id="dsh-a",
            project_id=7,
        ),
    )
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args: False)
    monkeypatch.setattr(
        dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: [root, child]
    )

    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="user-a"), context)

    assert payload["folderId"] == child.id
    # Filing updates the selected folder label, never the native execution cwd.
    assert payload["label"] == "API"
    assert payload["root"] == "/home/user/workspace/.projects/7"
    assert "projects" not in payload
    assert payload["folders"] == [
        {
            "id": root.id,
            "name": "Research",
            "parentId": None,
            "projectId": 7,
            "root": "/home/user/workspace/.projects/7",
            "label": "Research",
        },
        {
            "id": child.id,
            "name": "API",
            "parentId": root.id,
            "projectId": 7,
            "root": "/home/user/workspace/.projects/7/API",
            "label": "Research / API",
        },
    ]


def test_workspace_payload_lists_empty_and_nested_folders_by_full_path(monkeypatch):
    course = _folder("course", "Course")
    week = _folder("week", "Week 3", parent_id="course")
    notes = _folder("notes", "Notes", parent_id="week")
    other = _folder("other", "Notes")
    context = dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(user_id="user-a", folder_id=None, chat={}),
        session=SimpleNamespace(user_id="user-a", harness_session_id="dsh-a", project_id=None),
    )
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args: False)
    monkeypatch.setattr(
        dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: [notes, other, week, course]
    )

    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="user-a"), context)

    assert [(item["id"], item["label"]) for item in payload["folders"]] == [
        ("course", "Course"),
        ("week", "Course / Week 3"),
        ("notes", "Course / Week 3 / Notes"),
        ("other", "Notes"),
    ]


def test_persisted_subdirectory_controls_file_terminal_and_native_session_roots():
    root = "/home/user/workspace/.projects/7/src"
    context = dsh_web.DshChatContext(
        chat_id="chat-src",
        chat={},
        session={
            "user_id": "user-a",
            "project_id": 7,
            "harness_session_id": "dsh-src",
            "context_state": {"workspace_root": root},
        },
    )
    assert context.workspace_root == root
    assert dsh_web._workspace_rpc_path(context, "index.ts") == root + "/index.ts"
    assert dsh_web._workspace_rpc_path(context, "../package.json") is None
    assert dsh_web._terminal_session_id(
        "user-a", "chat-src", root
    ) != dsh_web._terminal_session_id(
        "user-a", "chat-app", "/home/user/workspace/.projects/7"
    )
    assert dsh_web._terminal_session_id(
        "user-a", "chat-src", root
    ) != dsh_web._terminal_session_id("user-b", "chat-src", root)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "native_state", ["unprepared", "stale", "prepared", "archive-error"]
)
async def test_selecting_existing_subdirectory_adds_one_independent_group_and_stays_on_hero(
    monkeypatch,
    native_state,
    caplog,
):
    draft_id = "draft-" + "9" * 32
    monkeypatch.setattr(dsh_web, "_embedded_model_directory_scope", lambda *_args: {
        "cache_key": "existing-owner-key", "cache_revision": "existing-authorized-revision",
    })
    root = "/home/user/workspace/.projects/7"
    user = SimpleNamespace(id="user-a", role="user")
    folders = [_folder("app", "app", 7)]
    monkeypatch.setattr(
        dsh_web,
        "_draft_contexts",
        {
            (user.id, draft_id): {
                "model_id": "model-a",
                "protocol": "responses",
                "project_id": 7,
                "workspace_folder_id": "app",
                "workspace_root": root,
                "harness_session_id": draft_id,
                "agent_mode": "minimal",
                "agent_preset": "minimal",
                "updated_at": time.time(),
            }
        },
    )
    monkeypatch.setattr(dsh_web, "_workspace_archive_tasks", set())
    monkeypatch.setattr(
        dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: folders
    )
    monkeypatch.setattr(
        dsh_web.Projects,
        "get_project_by_id",
        lambda project_id, user_id: (
            SimpleNamespace(id=7, name="app")
            if (project_id, user_id) == (7, "user-a")
            else None
        ),
    )
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda _chat_id: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda _chat_id: None)
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args: False)
    forbidden = MagicMock(
        side_effect=AssertionError(
            "Directory selection must not create a chat or contact DSH"
        )
    )
    monkeypatch.setattr(dsh_web.Chats, "insert_new_chat", forbidden)
    archive_started = asyncio.Event()
    release_archive = asyncio.Event()

    async def archive(_target, method, payload, *, rpc_id):
        if method == "session.projections":
            return {"asOfSeq": 3, "values": {"permissions": {"currentValue": "read-only"}}}
        assert method == "workspace.archiveSession"
        assert payload == {"sessionId": draft_id}
        archive_started.set()
        await release_archive.wait()
        if native_state == "archive-error":
            raise RuntimeError("archive unavailable")
        return {}

    native_created = native_state in {"prepared", "archive-error"}
    if native_state != "unprepared":
        dsh_web._draft_contexts[(user.id, draft_id)]["native_harness_session_id"] = (
            draft_id if native_created else "superseded-native-id"
        )
    target = SimpleNamespace()
    resolve_target = AsyncMock(return_value=target)
    target_rpc = AsyncMock(side_effect=archive)
    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    resolver = AsyncMock(return_value=root + "/src")
    monkeypatch.setattr(dsh_web, "_resolve_workspace_directory", resolver)
    inserted = []

    def insert(user_id, form):
        assert user_id == "user-a"
        item = _folder("src", form.name)
        item.meta = form.meta
        inserted.append(item)
        folders.append(item)
        return item

    monkeypatch.setattr(dsh_web.Folders, "insert_new_folder", insert)
    request = SimpleNamespace(
        query_params={}, json=AsyncMock(return_value={"directory": root + "/src"})
    )
    result = await dsh_web.bind_dsh_chat_workspace(request, draft_id, user)
    repeated = await dsh_web.bind_dsh_chat_workspace(request, draft_id, user)

    assert result["root"] == root + "/src"
    assert result["label"] == "src"
    assert result["chatPath"] == "/"
    assert result["folderId"] == "src"
    assert repeated["sessionId"] == result["sessionId"]
    assert result["modelDirectoryCacheKey"] == repeated["modelDirectoryCacheKey"] == "existing-owner-key"
    assert result["modelDirectoryRevision"] == repeated["modelDirectoryRevision"] == "existing-authorized-revision"
    assert all(item["parentId"] is None for item in result["folders"])
    assert len(inserted) == 1
    assert inserted[0].parent_id is None
    assert inserted[0].meta["workspace_root"] == root + "/src"
    assert inserted[0].meta["workspace_project_id"] == 7
    forbidden.assert_not_called()
    assert resolver.await_count == 2
    if native_created:
        tasks = tuple(dsh_web._workspace_archive_tasks)
        assert len(tasks) == 1
        await asyncio.wait_for(archive_started.wait(), timeout=1)
        assert not tasks[0].done()
        release_archive.set()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
        assert target_rpc.await_count == 2
        assert resolve_target.await_count == 2
        assert ("archive unavailable" in caplog.text) == (
            native_state == "archive-error"
        )
    else:
        resolve_target.assert_not_called()
        target_rpc.assert_not_called()
    assert not dsh_web._workspace_archive_tasks


@pytest.mark.asyncio
async def test_proxy_shutdown_waits_for_workspace_and_terminal_tasks_before_closing_transport(
    monkeypatch,
):
    settled = []
    started = [asyncio.Event(), asyncio.Event()]

    async def background(index):
        started[index].set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            settled.append(index)

    tasks = [asyncio.create_task(background(index)) for index in range(2)]
    await asyncio.wait_for(
        asyncio.gather(*(event.wait() for event in started)), timeout=1
    )
    monkeypatch.setattr(dsh_web, "_workspace_archive_tasks", {tasks[0]})
    monkeypatch.setattr(
        dsh_web, "_terminal_expiry_tasks", {(1, "user-a", "terminal"): tasks[1]}
    )
    for name in (
        "_proxy_session_locks",
        "_catalog_sync_locks",
        "_catalog_sync_completed",
        "_terminal_locks",
        "_terminal_leases",
        "_draft_materialization_locks",
        "_draft_contexts",
        "_workspace_rebind_locks",
    ):
        monkeypatch.setattr(dsh_web, name, {})
    monkeypatch.setattr(dsh_web, "_terminal_attached", set())

    async def close():
        assert sorted(settled) == [0, 1]
        assert all(task.done() for task in tasks)

    transport = SimpleNamespace(closed=False, close=AsyncMock(side_effect=close))
    monkeypatch.setattr(dsh_web, "_proxy_sessions", {1: transport})
    await asyncio.wait_for(dsh_web.close_dsh_web_proxy_sessions(), timeout=1)
    transport.close.assert_awaited_once()
    assert all(task.cancelled() for task in tasks)
    assert not dsh_web._workspace_archive_tasks
    assert not dsh_web._terminal_expiry_tasks


@pytest.mark.asyncio
async def test_directory_registration_rejects_an_active_conversation_before_filesystem_or_folder_writes(
    monkeypatch,
):
    context = dsh_web.DshChatContext(
        chat_id="chat-a",
        chat={},
        session={
            "id": "session-a",
            "user_id": "user-a",
            "project_id": 7,
            "harness_session_id": "dsh-a",
        },
    )
    monkeypatch.setattr(
        dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context)
    )
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_args: context)
    monkeypatch.setattr(
        dsh_web.Agents, "has_run_for_chat", lambda *_args: True
    )
    resolver = AsyncMock(
        side_effect=AssertionError("Locked chats must not inspect another directory")
    )
    monkeypatch.setattr(dsh_web, "_resolve_workspace_directory", resolver)
    with pytest.raises(dsh_web.HTTPException) as error:
        await dsh_web.bind_dsh_chat_workspace(
            SimpleNamespace(
                json=AsyncMock(
                    return_value={"directory": context.workspace_root + "/src"}
                )
            ),
            context.chat_id,
            SimpleNamespace(id="user-a"),
        )
    assert error.value.status_code == 409
    resolver.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [{"folderId": "foreign"}, {"createFolder": {"name": "New"}}])
async def test_draft_folder_selection_rejects_admitted_runs_before_folder_writes(monkeypatch, body):
    draft_id = "draft-" + "e" * 32
    context = dsh_web.DshChatContext(draft_id, {}, {
        "id": None, "user_id": "owner", "chat_id": None,
        "harness_session_id": "native-draft", "context_state": {},
    })
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_a: context)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda *_a: None)
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_a: True)
    folder_write = MagicMock(side_effect=AssertionError("an admitted draft must not create a folder"))
    monkeypatch.setattr(dsh_web.Folders, "insert_new_folder", folder_write)
    with pytest.raises(dsh_web.HTTPException) as refused:
        await dsh_web.bind_dsh_chat_workspace(SimpleNamespace(json=AsyncMock(return_value=body)),
            draft_id, SimpleNamespace(id="owner"))
    assert refused.value.status_code == 409
    folder_write.assert_not_called()
    assert context.harness_session_id == "native-draft"


@pytest.mark.asyncio
async def test_draft_folder_selection_rejects_foreign_folder_without_changing_native_binding(monkeypatch):
    draft_id = "draft-" + "f" * 32
    context = dsh_web.DshChatContext(draft_id, {}, {
        "id": None, "user_id": "owner", "chat_id": None,
        "harness_session_id": "native-draft", "context_state": {},
    })
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_a: context)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda *_a: None)
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_a: False)
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_a: [])
    native = AsyncMock(side_effect=AssertionError("unauthorized selection must not contact DSH"))
    update = MagicMock(side_effect=AssertionError("unauthorized selection must not update a draft"))
    monkeypatch.setattr(dsh_web, "_resolve_target", native)
    monkeypatch.setattr(dsh_web, "_update_ephemeral_draft", update)
    with pytest.raises(dsh_web.HTTPException) as refused:
        await dsh_web.bind_dsh_chat_workspace(
            SimpleNamespace(json=AsyncMock(return_value={"folderId": "foreign"})),
            draft_id, SimpleNamespace(id="owner"))
    assert refused.value.status_code == 400
    assert "owned" in refused.value.detail
    native.assert_not_called()
    update.assert_not_called()


def test_workspace_payload_distinguishes_materialized_draft_route(monkeypatch):
    """A persisted chat can keep a draft-shaped id but must replay history."""
    chat_id = "draft-" + "c" * 32
    context = dsh_web.DshChatContext(
        chat_id=chat_id,
        chat=SimpleNamespace(user_id="user-a", folder_id=None, chat={}),
        session=SimpleNamespace(
            id="agent-row",
            user_id="user-a",
            harness_session_id=chat_id,
            chat_id=chat_id,
            project_id=None,
        ),
    )
    monkeypatch.setattr(
        dsh_web.Projects, "get_projects_by_user_id", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: [])
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args: False)
    monkeypatch.setattr(
        dsh_web.Chats,
        "get_chat_by_id",
        lambda requested_id: SimpleNamespace(id=requested_id, user_id="user-a"),
    )

    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="user-a"), context)

    assert payload["chatPath"] == f"/c/{chat_id}"


def test_workspace_payload_uses_root_for_unmaterialized_draft(monkeypatch):
    chat_id = "draft-" + "d" * 32
    context = dsh_web.DshChatContext(
        chat_id=chat_id,
        chat=SimpleNamespace(user_id="user-a", folder_id=None, chat={}),
        session=SimpleNamespace(
            id=None,
            user_id="user-a",
            harness_session_id=chat_id,
            project_id=None,
        ),
    )
    monkeypatch.setattr(
        dsh_web.Projects, "get_projects_by_user_id", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: [])
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args: False)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_args: None)

    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="user-a"), context)

    assert payload["chatPath"] == "/"


@pytest.mark.asyncio
async def test_browser_draft_workspace_read_creates_no_chat_or_native_session(
    monkeypatch,
):
    draft_id = f"draft-{'a' * 32}"
    request = SimpleNamespace(
        query_params={"model": "model-a"},
        app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace())),
    )
    user = SimpleNamespace(id="user-a")
    monkeypatch.setattr(dsh_web, "_draft_contexts", {})
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda *_args: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda *_args: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_args: None)
    monkeypatch.setattr(
        dsh_web.Agents, "get_draft_session_by_route_id", lambda *_args: None
    )
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args: False)
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_args: [])
    monkeypatch.setattr(
        dsh_web,
        "_authorized_model_catalog",
        lambda *_args, **_kwargs: {"model-a": {"id": "model-a", "api_type": "responses"}},
    )
    monkeypatch.setattr(
        dsh_web,
        "_default_agent_mode",
        lambda _user: ("standard", {"base": "standard"}),
    )
    native_request = AsyncMock(
        side_effect=AssertionError("A draft read must not create a native session")
    )
    chat_write = MagicMock(
        side_effect=AssertionError("A draft read must not persist a chat")
    )
    session_write = MagicMock(
        side_effect=AssertionError("A draft read must not persist an AgentSession")
    )
    monkeypatch.setattr(dsh_web, "_target_rpc", native_request)
    monkeypatch.setattr(dsh_web.Chats, "insert_new_chat", chat_write)
    monkeypatch.setattr(dsh_web.Agents, "get_or_create_session", session_write)

    first = await dsh_web.dsh_chat_workspace(request, draft_id, user)
    reopened = await dsh_web.dsh_chat_workspace(request, draft_id, user)

    assert reopened == first
    assert first["chatId"] == draft_id
    assert first["chatPath"] == "/"
    assert first["folderId"] is None
    assert (
        "native_harness_session_id" not in dsh_web._draft_contexts[(user.id, draft_id)]
    )
    native_request.assert_not_called()
    chat_write.assert_not_called()
    session_write.assert_not_called()


@pytest.mark.asyncio
async def test_draft_materialization_assigns_the_project_folder(monkeypatch):
    draft_id = "draft-" + "a" * 32
    context = dsh_web.DshChatContext(
        chat_id=draft_id,
        chat=SimpleNamespace(user_id="user-a", chat={}),
        session=SimpleNamespace(
            id=None,
            user_id="user-a",
            project_id=7,
            harness_session_id=draft_id,
            model_id="model-a",
            context_state={},
        ),
    )
    inserted = []

    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda *_: None)
    monkeypatch.setattr(
        dsh_web.Projects,
        "get_project_by_id",
        lambda _project_id, _user_id: SimpleNamespace(name="Research"),
    )
    monkeypatch.setattr(
        dsh_web,
        "_select_workspace_folder",
        lambda *_args: ("folder-wangh", [], 7),
    )
    monkeypatch.setattr(
        dsh_web.Chats,
        "insert_new_chat",
        lambda _user_id, form, chat_id, meta=None: inserted.append(form)
        or SimpleNamespace(id=chat_id),
    )
    monkeypatch.setattr(
        dsh_web.Agents,
        "bind_draft_session_to_chat",
        lambda *_args, **_kwargs: object(),
    )
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_args: context)

    result = await dsh_web._materialize_dsh_draft(
        context, SimpleNamespace(id="user-a"), "model-a"
    )

    assert result is context
    assert len(inserted) == 1
    assert inserted[0].folder_id == "folder-wangh"
    assert inserted[0].project_id == 7


@pytest.mark.asyncio
async def test_deleted_materialized_draft_cannot_be_recreated_by_inflight_prompt(monkeypatch):
    draft_id = "draft-" + "d" * 32
    context = dsh_web.DshChatContext(chat_id=draft_id, chat={},
        session=SimpleNamespace(chat_id=draft_id, harness_session_id="native"))
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda *_: None)
    monkeypatch.setattr(dsh_web.Chats, "insert_new_chat", lambda *a, **kw: pytest.fail("deleted chat recreated"))
    with pytest.raises(dsh_web.HTTPException) as error:
        await dsh_web._materialize_dsh_draft(context, SimpleNamespace(id="owner"), "model")
    assert error.value.status_code == 404


def test_ephemeral_draft_starts_in_the_selected_project(monkeypatch):
    draft_id = "draft-" + "b" * 32
    request = SimpleNamespace(
        query_params={
            "model": "model-a",
            "projectId": "7",
            "folderId": "folder-child",
        },
    )
    user = SimpleNamespace(id="user-a")
    dsh_web._draft_contexts.clear()
    monkeypatch.setattr(
        dsh_web,
        "_authorized_model_catalog",
        lambda *_args: {"model-a": {"id": "model-a", "api_type": "responses"}},
    )
    monkeypatch.setattr(
        dsh_web,
        "_default_agent_mode",
        lambda _user: ("minimal", {"base": "minimal"}),
    )
    monkeypatch.setattr(
        dsh_web.Projects,
        "get_project_by_id",
        lambda project_id, user_id: (
            SimpleNamespace(id=project_id, user_id=user_id, name="Research")
        ),
    )
    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [
            _folder("folder-root", "Research", 7),
            _folder("folder-child", "src", parent_id="folder-root"),
        ],
    )

    context = dsh_web._ephemeral_draft_context(user, draft_id, request)
    monkeypatch.setattr(
        dsh_web.Chats,
        "get_chat_metadata_by_id_and_user_id",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("an active in-memory draft must not query chats")
        ),
    )
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_draft_session_by_route_id",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("an active in-memory draft must not query agent sessions")
        ),
    )
    recovered = dsh_web._resolve_chat_context(user, draft_id)

    assert context is not None
    assert context.session["project_id"] == 7
    assert context.session["context_state"]["workspace_folder_id"] == "folder-child"
    assert context.workspace_root == "/home/user/workspace/.projects/7/src"
    assert recovered is not None
    assert recovered.session["project_id"] == 7
    assert recovered.session["context_state"]["workspace_folder_id"] == "folder-child"
    dsh_web._draft_contexts.clear()


@pytest.mark.asyncio
async def test_scoped_surface_resolves_once_with_the_request(monkeypatch):
    import threading

    request = SimpleNamespace(query_params={"model": "model-a"})
    user = SimpleNamespace(id="user-a")
    context = SimpleNamespace(chat_id="chat-a")
    calls = []
    event_loop_thread = threading.get_ident()

    def resolve(given_user, chat_id, given_request):
        assert threading.get_ident() != event_loop_thread
        calls.append((given_user, chat_id, given_request))
        return context

    monkeypatch.setattr(dsh_web, "_resolve_chat_context", resolve)

    assert (
        await dsh_web._resolve_scoped_surface_context(request, user, "chat-a")
        is context
    )
    assert calls == [(user, "chat-a", request)]


@pytest.mark.asyncio
async def test_draft_model_reads_wait_for_initial_selection(monkeypatch):
    import asyncio

    user = SimpleNamespace(id="draft-owner")
    context = SimpleNamespace(chat_id="draft-initialization")
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, context.chat_id): {}})
    monkeypatch.setattr(dsh_web, "_draft_materialization_locks", {})
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_ephemeral_draft_context", lambda *args: context)
    creating = asyncio.Event()
    selected = asyncio.Event()
    paths = []

    async def proxy(request, path, user, **kwargs):
        paths.append(path)
        if path == "api/session/create":
            creating.set()
            await selected.wait()
        return path

    monkeypatch.setattr(dsh_web, "_proxy_http", proxy)
    create = asyncio.create_task(dsh_web.dsh_web_chat_proxy(None, context.chat_id, "api/session/create", user))
    await creating.wait()
    models = asyncio.create_task(dsh_web.dsh_web_chat_proxy(None, context.chat_id, "api/session/modelCatalog", user))
    await asyncio.sleep(0)
    assert paths == ["api/session/create"]
    selected.set()
    await asyncio.gather(create, models)
    assert paths == ["api/session/create", "api/session/modelCatalog"]
