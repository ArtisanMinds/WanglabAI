from types import SimpleNamespace

import pytest

from open_webui.routers import dsh_web


def _folder(folder_id: str, name: str, project_id=None):
    meta = {} if project_id is None else {dsh_web._WANGH_PROJECT_FOLDER_KEY: project_id}
    return SimpleNamespace(id=folder_id, name=name, meta=meta)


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


def test_project_chat_folder_switches_auto_folder_and_preserves_manual_folder(
    monkeypatch,
):
    old = _folder("folder-old", "Old", 1)
    new = _folder("folder-new", "New", 2)
    chat = SimpleNamespace(folder_id=old.id)
    updates = []

    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [old, new],
    )
    monkeypatch.setattr(
        dsh_web.Chats,
        "get_chat_by_id_and_user_id",
        lambda *_args: chat,
    )
    monkeypatch.setattr(
        dsh_web.Chats,
        "update_chat_folder_id_by_id_and_user_id",
        lambda _chat_id, _user_id, folder_id: updates.append(folder_id)
        or SimpleNamespace(folder_id=folder_id),
    )

    assert dsh_web._sync_project_chat_folder("user-a", "chat-a", 1, 2, "New") == new.id
    assert updates == [new.id]

    chat.folder_id = "folder-user"
    updates.clear()
    assert (
        dsh_web._sync_project_chat_folder("user-a", "chat-a", 2, None, None)
        == "folder-user"
    )
    assert updates == []


def test_project_binding_overrides_a_manual_sidebar_folder(monkeypatch):
    project_folder = _folder("folder-project", "Research", 7)
    chat = SimpleNamespace(folder_id="folder-manual")
    updates = []

    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [project_folder],
    )
    monkeypatch.setattr(
        dsh_web.Chats,
        "get_chat_by_id_and_user_id",
        lambda *_args: chat,
    )
    monkeypatch.setattr(
        dsh_web.Chats,
        "update_chat_folder_id_by_id_and_user_id",
        lambda _chat_id, _user_id, folder_id: updates.append(folder_id)
        or SimpleNamespace(folder_id=folder_id),
    )

    assert (
        dsh_web._sync_project_chat_folder("user-a", "chat-a", None, 7, "Research")
        == project_folder.id
    )
    assert updates == [project_folder.id]


def test_project_chat_folder_creates_missing_auto_folder(monkeypatch):
    chat = SimpleNamespace(folder_id=None)
    created = _folder("folder-new", "New", 2)
    updates = []
    insert_calls = []

    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [],
    )
    monkeypatch.setattr(
        dsh_web.Folders,
        "insert_new_folder",
        lambda _user_id, form: insert_calls.append(form) or created,
    )
    monkeypatch.setattr(
        dsh_web.Chats,
        "get_chat_by_id_and_user_id",
        lambda *_args: chat,
    )
    monkeypatch.setattr(
        dsh_web.Chats,
        "update_chat_folder_id_by_id_and_user_id",
        lambda _chat_id, _user_id, folder_id: updates.append(folder_id)
        or SimpleNamespace(folder_id=folder_id),
    )

    assert (
        dsh_web._sync_project_chat_folder("user-a", "chat-a", 2, 2, "New") == created.id
    )
    assert len(insert_calls) == 1
    assert updates == [created.id]


def test_workspace_payload_avoids_folder_query_when_chat_is_already_sorted(monkeypatch):
    context = dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(user_id="user-a", folder_id="folder-user", chat={}),
        session=SimpleNamespace(
            harness_session_id="dsh-a",
            project_id=7,
        ),
    )
    monkeypatch.setattr(
        dsh_web.Projects, "get_projects_by_user_id", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_args, **_kwargs: [])

    def unexpected_folder_read(*_args, **_kwargs):
        raise AssertionError("folder index should not be read for a bound chat")

    monkeypatch.setattr(
        dsh_web.Folders, "get_folders_by_user_id", unexpected_folder_read
    )

    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="user-a"), context)

    assert payload["folderId"] == "folder-user"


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
            project_id=None,
        ),
    )
    monkeypatch.setattr(
        dsh_web.Projects, "get_projects_by_user_id", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_args, **_kwargs: [])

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
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_args, **_kwargs: [])

    payload = dsh_web._workspace_binding_payload(SimpleNamespace(id="user-a"), context)

    assert payload["chatPath"] == "/"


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
        "_ensure_project_folder",
        lambda _user_id, _project_id, _name: _folder("folder-wangh", "Research", 7),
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
        query_params={"model": "model-a", "projectId": "7"},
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
    assert context.workspace_root == "/home/user/workspace/.projects/7"
    assert recovered is not None
    assert recovered.session["project_id"] == 7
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
