from types import SimpleNamespace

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


def test_project_folder_tree_uses_native_parent_ids_and_stops_at_other_workspace():
    root = _folder("root", "Research", 7)
    child = _folder("child", "API", parent_id="root")
    nested = _folder("nested", "Release", parent_id="child")
    foreign_root = _folder("foreign", "Other", 8, parent_id="root")
    foreign_child = _folder("foreign-child", "Private", parent_id="foreign")

    assert [
        folder.id
        for folder in dsh_web._project_folder_tree(
            [root, child, nested, foreign_root, foreign_child], 7
        )
    ] == ["root", "child", "nested"]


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
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: [root, child]
    )

    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="user-a"), context)

    assert payload["folderId"] == child.id
    assert payload["label"] == "Research / API"
    assert "projects" not in payload
    assert payload["folders"] == [
        {"id": root.id, "name": "Research", "parentId": None, "projectId": 7},
        {"id": child.id, "name": "API", "parentId": root.id, "projectId": 7},
    ]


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
    monkeypatch.setattr(
        dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: []
    )
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_args, **_kwargs: [])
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
    monkeypatch.setattr(
        dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: []
    )
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_args, **_kwargs: [])

    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="user-a"), context)

    assert payload["chatPath"] == "/"


@pytest.mark.asyncio
async def test_browser_draft_prepare_warms_native_session_without_creating_chat(monkeypatch):
    draft_id = f"draft-{'a' * 32}"
    context = dsh_web.DshChatContext(
        chat_id=draft_id,
        chat={"id": draft_id, "user_id": "user-a", "chat": {}},
        session={
            "id": None,
            "user_id": "user-a",
            "chat_id": None,
            "harness_session_id": draft_id,
            "model_id": "model-a",
            "project_id": None,
            "context_state": {"agent_mode": "minimal", "agent_preset": "minimal"},
        },
    )
    target = SimpleNamespace()
    calls = []

    async def resolve_context(_request, _user, chat_id):
        assert chat_id == draft_id
        return context

    async def ensure_catalog(_request, _user, resolved):
        assert resolved is context
        return target

    async def rpc(_target, method, payload, *, rpc_id):
        calls.append((method, payload, rpc_id))
        return {"sessionId": draft_id}

    async def select_model(_target, _request, _user, resolved):
        assert resolved is context

    async def apply_capabilities(_target, _user, resolved, mode_id):
        assert resolved is context
        assert mode_id == "minimal"

    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve_context)
    monkeypatch.setattr(dsh_web, "_ensure_model_catalog", ensure_catalog)
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    monkeypatch.setattr(dsh_web, "_select_initial_context_model", select_model)
    monkeypatch.setattr(dsh_web, "_apply_agent_mode_capabilities", apply_capabilities)
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, _context: {"chatId": draft_id, "sessionId": draft_id},
    )

    result = await dsh_web.prepare_dsh_chat(
        SimpleNamespace(), draft_id, SimpleNamespace(id="user-a")
    )

    assert result == {"chatId": draft_id, "sessionId": draft_id}
    assert calls[0][0] == "session.create"
    assert calls[0][1] == {
        "sessionId": draft_id,
        "cwd": context.workspace_root,
        "agentPreset": "minimal",
    }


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

    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda _chat_id: None)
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
        lambda _user_id, form, chat_id: inserted.append(form)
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
        dsh_web,
        "_select_workspace_folder",
        lambda *_args: ("folder-child", [], 7),
    )

    context = dsh_web._ephemeral_draft_context(user, draft_id, request)
    monkeypatch.setattr(
        dsh_web.Chats,
        "get_chat_by_id",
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
    assert context.workspace_root == "/home/user/workspace/.projects/7"
    assert recovered is not None
    assert recovered.session["project_id"] == 7
    assert recovered.session["context_state"]["workspace_folder_id"] == "folder-child"
    dsh_web._draft_contexts.clear()


@pytest.mark.asyncio
async def test_scoped_surface_resolves_once_with_the_request(monkeypatch):
    request = SimpleNamespace(query_params={"model": "model-a"})
    user = SimpleNamespace(id="user-a")
    context = SimpleNamespace(chat_id="chat-a")
    calls = []

    def resolve(given_user, chat_id, given_request):
        calls.append((given_user, chat_id, given_request))
        return context

    monkeypatch.setattr(dsh_web, "_resolve_chat_context", resolve)

    assert (
        await dsh_web._resolve_scoped_surface_context(request, user, "chat-a")
        is context
    )
    assert calls == [(user, "chat-a", request)]
