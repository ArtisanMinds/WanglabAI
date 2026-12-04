import asyncio
import base64
import copy
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException, Request
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from PIL import Image

from open_webui.models.agents import AgentSession
from open_webui.models.chats import Chat, ChatFile, ChatModel
from open_webui.models.files import File, FileModel
from open_webui.models.users import UserSettings
from open_webui.routers import dsh_history as history, dsh_web
from open_webui.routers.agent_files import WorkspaceScope


@pytest.fixture
def source():
    return ChatModel(
        id="old-image",
        user_id="owner",
        title="Original title",
        created_at=100,
        updated_at=200,
        folder_id="folder-a",
        chat={
            "models": ["image-alias"],
            "params": {"temperature": 0.4},
            "usage": {"new_api_quota": 19},
            "history": {
                "currentId": "answer-b",
                "messages": {
                    "prompt": {
                        "id": "prompt",
                        "role": "user",
                        "content": "Draw this",
                        "parentId": None,
                        "timestamp": 101,
                        "files": [
                            {"type": "image", "url": "/api/v1/files/input/content"}
                        ],
                    },
                    "answer-a": {
                        "id": "answer-a",
                        "parentId": "prompt",
                        "role": "assistant",
                        "content": "Inactive branch",
                    },
                    "answer-b": {
                        "id": "answer-b",
                        "parentId": "prompt",
                        "role": "assistant",
                        "timestamp": 102,
                        "content": "![](/api/v1/files/generated/content)",
                        "model": "actual-image-model",
                        "done": True,
                        "usage": {"new_api_quota": 19},
                    },
                },
            },
        },
    )


def image_ref():
    return {
        "attachmentId": "openwebui:owner:input", "name": "input.png",
        "mediaType": "image/png", "bytes": 67, "width": 1, "height": 1,
    }


def test_history_selects_active_branch_preserving_ids_files_and_saved_model(source):
    original = copy.deepcopy(source.chat)
    events = history.history_events(source, "image-alias", images={"input": image_ref()})
    assert [item["seq"] for item in events] == list(range(6))
    assert events[1]["data"]["id"] == "prompt"
    assert events[1]["time"] == 101000
    assert events[1]["data"]["content"] == [
        {"type": "text", "text": "Draw this"},
        {"type": "image", "attachment": image_ref()},
    ]
    assistant = events[3]["data"]
    assert assistant["message"]["id"] == "answer-b"
    assert assistant["message"]["source"]["model"] == "actual-image-model"
    assert (
        assistant["message"]["content"][0]["text"]
        == "![](/api/v1/files/generated/content)"
    )
    assert "usage" not in assistant
    assert "Inactive branch" not in json.dumps(events)
    assert events[-1]["data"]["reason"] == {"kind": "completed"}
    assert source.chat == original


def test_history_balances_stopped_tail_and_reads_older_ordered_messages(source):
    source.chat = {
        "messages": [
            {"id": "old-u", "role": "user", "content": "first"},
            {"id": "old-a", "role": "assistant", "done": False, "content": "partial"},
            {"id": "last-u", "role": "user", "content": "stopped before reply"},
        ]
    }
    events = history.history_events(source, "image-alias")
    assert events[3]["data"]["interrupted"] is True
    assert [
        item["data"]["reason"] for item in events if item["type"] == "turn/end"
    ] == [
        {"kind": "interrupted"},
        {"kind": "interrupted"},
    ]


def test_incomplete_parent_chain_is_not_imported_as_complete_history(source):
    source.chat["history"]["messages"]["prompt"]["parentId"] = "missing-parent"
    with pytest.raises(HTTPException, match="branch is incomplete"):
        history.history_events(source, "image-alias")


def test_roleless_legacy_placeholder_uses_saved_complete_branch(source):
    saved = [
        source.chat["history"]["messages"]["prompt"],
        source.chat["history"]["messages"]["answer-b"],
    ]
    source.chat["messages"] = saved
    source.chat["history"]["messages"]["placeholder"] = {"parentId": "missing-parent"}
    source.chat["history"]["currentId"] = "placeholder"
    original = copy.deepcopy(source.chat)
    events = history.history_events(source, "image-alias")
    assert events[1]["data"]["id"] == "prompt"
    assert events[3]["data"]["message"]["id"] == "answer-b"
    assert "placeholder" not in json.dumps(events)
    assert source.chat == original


def test_roleless_placeholder_does_not_accept_an_incomplete_saved_branch(source):
    source.chat["messages"] = [{"id": "answer", "role": "assistant", "parentId": "missing"}]
    source.chat["history"]["messages"]["placeholder"] = {"parentId": "missing"}
    source.chat["history"]["currentId"] = "placeholder"
    with pytest.raises(HTTPException, match="branch is incomplete"):
        history.history_events(source, "image-alias")


def test_stale_branch_pointer_uses_the_complete_saved_displayed_branch(source):
    source.chat["messages"] = [
        source.chat["history"]["messages"]["prompt"],
        source.chat["history"]["messages"]["answer-b"],
    ]
    source.chat["history"]["messages"]["detached"] = {
        "id": "detached", "role": "assistant", "parentId": "missing", "content": "Detached reply"
    }
    source.chat["history"]["currentId"] = "detached"
    events = history.history_events(source, "image-alias")
    assert events[3]["data"]["message"]["id"] == "answer-b"
    assert source.chat["history"]["messages"]["detached"]["content"] == "Detached reply"


def test_broken_error_cursor_uses_latest_complete_saved_tree_branch(source, caplog):
    messages = source.chat["history"]["messages"]
    messages["detached"] = {
        "id": "detached", "role": "assistant", "parentId": "missing", "content": "Detached reply"
    }
    messages["placeholder"] = {"parentId": "missing", "error": {"message": "Failed"}}
    source.chat["history"]["currentId"] = "placeholder"
    source.chat["messages"] = [messages["placeholder"]]
    original = copy.deepcopy(source.chat)

    events = history.history_events(source, "image-alias")

    assert events[1]["data"]["id"] == "prompt"
    assert events[3]["data"]["message"]["id"] == "answer-b"
    assert "Detached reply" not in json.dumps(events)
    assert "saved branch answer-b" in caplog.text
    assert source.chat == original


def test_broken_error_cursor_cannot_invent_a_missing_root(source):
    messages = source.chat["history"]["messages"]
    messages["prompt"]["parentId"] = "missing"
    messages["placeholder"] = {"parentId": "missing", "error": {"message": "Failed"}}
    source.chat["history"]["currentId"] = "placeholder"
    source.chat["messages"] = [messages["placeholder"]]

    with pytest.raises(HTTPException, match="branch is incomplete"):
        history.history_events(source, "image-alias")


@pytest.fixture
def database(source):
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    AgentSession.__table__.create(engine)
    File.__table__.create(engine)
    ChatFile.__table__.create(engine)
    with Session(engine) as session:
        session.add(Chat(**source.model_dump()))
        session.commit()
        yield session
    engine.dispose()


def bind(source, database, files=None):
    return history._bind_history(
        source,
        SimpleNamespace(id="owner"),
        session_id="image-old-image",
        worker_url="http://worker-a",
        root="/home/user/workspace/project/src",
        project_id=None,
        model_id="image-alias",
        protocol="openai-completions",
        files=files,
        db=database,
    )


def test_binding_is_atomic_idempotent_and_retains_complete_original_chat(
    source, database
):
    context = bind(source, database)
    saved = database.get(Chat, source.id)
    assert saved.updated_at == source.updated_at
    assert saved.folder_id == source.folder_id
    assert saved.title == source.title
    assert saved.chat == {
        **source.chat,
        "wangh_surface": "dsh",
        "harness_session_id": "image-old-image",
    }
    assert context.harness_session_id == "image-old-image"
    assert context.workspace_root == "/home/user/workspace/project/src"
    reopened = dsh_web._normalize_scoped_rpc_envelope(
        context,
        {"method": "session.create", "payload": {}},
        SimpleNamespace(id="owner", settings=UserSettings(ui=None)),
    )
    assert reopened["payload"] == {
        "sessionId": "image-old-image",
        "cwd": "/home/user/workspace/project/src",
        "agentPreset": "minimal",
        "permissionPreset": "workspace-write",
    }
    listing = dsh_web._normalize_scoped_rpc_envelope(
        context,
        {"method": "session.list", "payload": {"sessionIds": ["another-user-session"]}},
        SimpleNamespace(id="owner"),
    )
    assert listing["payload"] == {"sessionIds": ["image-old-image"]}
    assert bind(source, database).session.id == context.session.id
    assert database.query(AgentSession).count() == 1


def test_binding_rejects_concurrently_changed_history(source, database):
    database.get(Chat, source.id).chat = {"models": ["other-model"]}
    database.commit()
    with pytest.raises(HTTPException, match="changed during import"):
        bind(source, database)
    assert database.query(AgentSession).count() == 0


def test_failed_session_insert_does_not_publish_dsh_chat_marker(source, database):
    def fail(*_args):
        raise RuntimeError("persistence unavailable")

    event.listen(AgentSession, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="persistence unavailable"):
            bind(source, database)
    finally:
        event.remove(AgentSession, "before_insert", fail)
        database.rollback()
    assert database.get(Chat, source.id).chat == source.chat
    assert database.query(AgentSession).count() == 0


@pytest.fixture
def route(monkeypatch, source):
    read = Mock(return_value=source)
    metadata = Mock(return_value=source.model_copy(update={"chat": {"models": ["image-alias"]}}))
    catalog = Mock(return_value={"image-alias": {"id": "image-alias"}})
    target = dsh_web.DshProxyTarget(
        "http://worker-a/agent", {}, {}, "shared-dsh", "default", False
    )
    rpc = AsyncMock(return_value={"sessionId": "history-060-old-image"})
    binding = Mock(return_value=dsh_web.DshChatContext(
        source.id,
        source.model_copy(update={"chat": {"models": ["image-alias"], "wangh_surface": "dsh", "harness_session_id": "history-060-old-image"}}),
        SimpleNamespace(model_id="image-alias"),
    ))
    monkeypatch.setattr(history.Chats, "get_chat_by_id_and_user_id", read)
    monkeypatch.setattr(history.Chats, "get_chat_metadata_by_id_and_user_id", metadata)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", catalog)
    monkeypatch.setattr(history, "_historical_assets", Mock(return_value=({}, {"input": image_ref()})))
    monkeypatch.setattr(
        history, "protocol_for_model", lambda _model: "openai-completions"
    )
    monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    monkeypatch.setattr(history, "_bind_history", binding)
    prepare = AsyncMock()
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", prepare)
    monkeypatch.setattr(
        history,
        "get_conversation_workspace_target",
        Mock(
            return_value=(
                WorkspaceScope("owner", None, None, "/workspace/project"),
                "src",
            )
        ),
    )
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        Mock(return_value={"chatId": source.id, "sessionId": "history-060-old-image"}),
    )
    model_metadata = Mock(return_value={
        "cache_key": "existing-owner-key", "cache_revision": "existing-authorized-revision",
    })
    monkeypatch.setattr(dsh_web, "_embedded_model_directory_scope", model_metadata)
    return SimpleNamespace(
        read=read, metadata=metadata, catalog=catalog, rpc=rpc, binding=binding,
        prepare=prepare, model_metadata=model_metadata,
    )


def invoke(user=None):
    return asyncio.run(
        history.import_history(
            SimpleNamespace(), "old-image", user or SimpleNamespace(id="owner", role="user")
        )
    )


def test_service_import_finishes_before_binding_and_uses_saved_workspace(route):
    async def rpc(*_args, **_kwargs):
        route.binding.assert_not_called()
        return {"sessionId": "history-060-old-image"}

    route.rpc.side_effect = rpc
    opened = invoke()
    assert opened["workspace"] == {
        "chatId": "old-image", "sessionId": "history-060-old-image",
        "modelDirectoryCacheKey": "existing-owner-key",
        "modelDirectoryRevision": "existing-authorized-revision",
    }
    assert opened["id"] == "old-image"
    assert opened["chat"]["history"] == {"messages": {}, "currentId": None}
    route.read.assert_called_once_with("old-image", "owner")
    payload = route.rpc.call_args.args[2]
    assert payload["sessionId"] == "history-060-old-image"
    assert payload["cwd"] == "/workspace/project/src"
    assert payload["agentPreset"] == "minimal"
    assert route.binding.call_args.kwargs["root"] == payload["cwd"]
    route.prepare.assert_not_called()


def test_import_failure_keeps_original_chat_unbound(route):
    route.rpc.side_effect = RuntimeError("flush failed")
    with pytest.raises(RuntimeError, match="flush failed"):
        invoke()
    route.binding.assert_not_called()
    route.prepare.assert_not_called()


def test_import_requires_owned_chat_before_loading_history_or_model_catalog(route):
    route.metadata.return_value = None
    with pytest.raises(HTTPException) as error:
        invoke()
    assert error.value.status_code == 404
    route.read.assert_not_called()
    route.catalog.assert_not_called()
    route.rpc.assert_not_called()
    route.prepare.assert_not_called()
    route.binding.assert_not_called()
    route.model_metadata.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("already_bound", [True, False])
async def test_history_binding_keeps_authorized_catalog_scope_for_resident_retarget(route, monkeypatch, already_bound):
    context = route.binding.return_value
    if already_bound:
        route.metadata.return_value = context.chat
        monkeypatch.setattr(dsh_web, "_resolve_chat_context", Mock(return_value=context))
    request = SimpleNamespace()
    user = SimpleNamespace(id="owner", role="user")
    opened = await history.import_history(request, "old-image", user)
    assert opened["workspace"]["modelDirectoryCacheKey"] == "existing-owner-key"
    assert opened["workspace"]["modelDirectoryRevision"] == "existing-authorized-revision"
    route.model_metadata.assert_called_once_with(request, user)


@pytest.mark.asyncio
@pytest.mark.parametrize("already_bound", [True, False])
async def test_history_navigation_finishes_while_folder_preparation_is_blocked(route, monkeypatch, already_bound):
    gate = asyncio.Event()

    async def blocked_prepare(*_args, **_kwargs):
        await gate.wait()

    prepare = AsyncMock(side_effect=blocked_prepare)
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", prepare)
    if already_bound:
        context = route.binding.return_value
        route.metadata.return_value = context.chat
        monkeypatch.setattr(dsh_web, "_resolve_chat_context", Mock(return_value=context))
    # The event remains unset: awaiting or scheduling the folder import would
    # either stall this request or make prepare.call_count nonzero.
    opened = await asyncio.wait_for(history.import_history(
        SimpleNamespace(), "old-image", SimpleNamespace(id="owner", role="user")), timeout=0.5)
    assert opened["id"] == "old-image" and not gate.is_set()
    prepare.assert_not_called()
    if not already_bound:
        payload = route.rpc.call_args.args[2]
        assert payload["cwd"] == route.binding.call_args.kwargs["root"] == "/workspace/project/src"


def test_already_bound_chat_uses_metadata_without_reading_historical_json(route, monkeypatch):
    context = route.binding.return_value
    route.metadata.return_value = context.chat
    resolve = Mock(return_value=context)
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", resolve)
    assert invoke()["id"] == "old-image"
    route.metadata.assert_called_once_with("old-image", "owner")
    assert resolve.call_args.kwargs == {"metadata": context.chat}
    route.read.assert_not_called()
    route.catalog.assert_not_called()
    route.rpc.assert_not_called()
    route.prepare.assert_not_called()


def test_non_image_history_uses_the_same_import_route(route):
    route.catalog.return_value = {"text-model": {"id": "text-model"}}
    invoke()
    assert route.binding.call_args.kwargs["model_id"] == "text-model"


def test_legacy_history_larger_than_20_mib_is_imported_without_upload_limit(route):
    # The 20 MiB image/request budget is not a conversation-history limit.
    content = "x" * (20 * 1024 * 1024 + 1)
    route.read.return_value.chat = {
        "models": ["text-model"],
        "messages": [{"id": "large-prompt", "role": "user", "content": content}],
    }
    route.catalog.return_value = {"text-model": {"id": "text-model"}}

    opened = invoke()

    assert opened["imported"] is True
    events = route.rpc.call_args.args[2]["events"]
    prompt = next(event for event in events if event["type"] == "user/message")
    assert len(prompt["data"]["content"][0]["text"]) == len(content)
    route.binding.assert_called_once()


def test_removed_historical_model_uses_typed_user_preferences(route):
    route.catalog.return_value = {
        "first-model": {"id": "first-model"},
        "preferred-model": {"id": "preferred-model"},
    }
    invoke(SimpleNamespace(
        id="owner", role="user", settings=UserSettings(ui={"models": ["preferred-model"]})
    ))
    assert route.binding.call_args.kwargs["model_id"] == "preferred-model"
    message = route.rpc.call_args.args[2]["events"][3]["data"]["message"]
    assert message["source"]["model"] == "actual-image-model"


def test_removed_historical_model_accepts_empty_typed_settings(route):
    route.catalog.return_value = {"text-model": {"id": "text-model"}}
    invoke(SimpleNamespace(id="owner", role="user", settings=UserSettings(ui=None)))
    assert route.binding.call_args.kwargs["model_id"] == "text-model"


def test_documents_keep_native_cards_and_extracted_context_once(source):
    document = FileModel(
        id="paper", user_id="owner", filename="Research note.pdf", path="/retained/paper.pdf",
        data={"content": "The extracted document."}, meta={}, created_at=0, updated_at=0,
    )
    message = {"id": "document-user", "role": "user", "content": "Summarize it", "files": [{"id": "paper", "name": "old label"}]}
    source.chat = {"messages": [message, {**message, "id": "follow-up"}]}
    events = history.history_events(source, "text-model", files={"paper": document})
    users = [event["data"] for event in events if event["type"] == "user/message"]
    assert users[0]["content"][0]["text"] == '@"/api/v1/files/paper/content/Research%20note.pdf"\n'
    contexts = [message for message in users if message["source"]["kind"] == "plugin"]
    assert len(contexts) == 1
    assert contexts[0]["content"] == [{"type": "text", "text": "Research note.pdf\n\nThe extracted document."}]


def test_historical_images_use_original_bytes_without_copying(source, monkeypatch, tmp_path):
    path = tmp_path / "original.png"
    Image.new("RGB", (3, 2)).save(path)
    record = FileModel(id="input", user_id="owner", filename="original.png", path=str(path), meta={"content_type": "image/png"}, created_at=0, updated_at=0)
    read = Mock(return_value=[record])
    monkeypatch.setattr(history.Files, "get_files_by_ids", read)
    monkeypatch.setattr(history.Storage, "get_file", lambda value: value)
    files, images = history._historical_assets(source, SimpleNamespace(id="owner", role="user"))
    assert list(files) == ["input"]
    assert images["input"] == {"attachmentId": "openwebui:owner:input", "mediaType": "image/png", "bytes": path.stat().st_size, "width": 3, "height": 2, "name": "original.png"}
    assert list(tmp_path.iterdir()) == [path]
    read.assert_called_once_with(["input", "generated"])


def test_large_historical_image_retains_original_file_and_preview(source, monkeypatch, tmp_path):
    path = tmp_path / "large.png"
    Image.new("RGB", (3, 2)).save(path)
    record = FileModel(id="input", user_id="owner", filename="large.png", path=str(path), meta={"content_type": "image/png"}, created_at=0, updated_at=0)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 2)
    monkeypatch.setattr(history.Files, "get_files_by_ids", lambda _ids: [record])
    monkeypatch.setattr(history.Storage, "get_file", lambda value: value)
    files, images = history._historical_assets(source, SimpleNamespace(id="owner", role="user"))
    assert files["input"] == record
    assert images == {}
    events = history.history_events(source, "image-alias", files=files, images=images)
    assert events[1]["data"]["content"][0]["text"] == '@"/api/v1/files/input/content/large.png"\n'
    assert path.is_file()


def test_binding_links_files_to_their_original_message(source, database):
    record = File(id="input", user_id="owner", filename="original.png", meta={}, created_at=0, updated_at=0)
    database.add(record)
    database.commit()
    bind(source, database, {"input": FileModel.model_validate(record)})
    linked = database.query(ChatFile).one()
    assert (linked.chat_id, linked.message_id, linked.file_id) == ("old-image", "prompt", "input")


def test_inactive_branch_files_keep_their_source_chat_and_message(source, database, monkeypatch):
    record = File(id="inactive-file", user_id="owner", filename="notes.pdf", path="/retained/notes.pdf", meta={}, created_at=0, updated_at=0)
    database.add(record)
    source.chat["history"]["messages"]["answer-a"]["files"] = [{"id": record.id}]
    database.get(Chat, source.id).chat = copy.deepcopy(source.chat)
    database.commit()
    read = Mock(return_value=[FileModel.model_validate(record)])
    monkeypatch.setattr(history.Files, "get_files_by_ids", read)
    files, _ = history._historical_assets(source, SimpleNamespace(id="owner", role="user"))
    bind(source, database, files)
    linked = database.query(ChatFile).one()
    assert (linked.chat_id, linked.message_id, linked.file_id) == ("old-image", "answer-a", "inactive-file")
    assert "Inactive branch" not in json.dumps(history.history_events(source, "image-alias", files=files))


def test_inline_images_enter_native_file_storage_once_and_preserve_source_json(source, monkeypatch, tmp_path):
    image = io.BytesIO()
    Image.new("RGB", (3, 2)).save(image, format="PNG")
    url = "data:image/png;base64," + base64.b64encode(image.getvalue()).decode("ascii")
    source.chat = {"messages": [
        {"id": "user-inline", "role": "user", "content": [{"type": "image_url", "image_url": {"url": url}}]},
        {"id": "assistant-inline", "role": "assistant", "content": f"![Result]({url})"},
    ]}
    original = copy.deepcopy(source.chat)
    records = {}
    monkeypatch.setattr(history.Files, "get_file_by_id_and_user_id", lambda file_id, user_id: records.get(file_id))
    monkeypatch.setattr(history.Storage, "get_file", lambda value: value)

    def upload(stream, filename, metadata):
        path = tmp_path / filename
        data = stream.read()
        path.write_bytes(data)
        return data, str(path)

    def insert(user_id, form):
        record = FileModel(**form.model_dump(), user_id=user_id, created_at=0, updated_at=0)
        records[record.id] = record
        return record

    upload_call = Mock(side_effect=upload)
    monkeypatch.setattr(history.Storage, "upload_file", upload_call)
    monkeypatch.setattr(history.Files, "insert_new_file", insert)
    owner = SimpleNamespace(id="owner", role="user")
    files, images = history._historical_assets(source, owner)
    first = history.history_events(source, "image-alias", files=files, images=images)
    repeated_files, repeated_images = history._historical_assets(source, owner)
    assert history.history_events(source, "image-alias", files=repeated_files, images=repeated_images) == first
    assert source.chat == original
    assert len(files) == 1
    upload_call.assert_called_once()
    image_block = first[1]["data"]["content"][0]
    assert image_block["type"] == "image"
    file_id = next(iter(files))
    assert image_block["attachment"]["attachmentId"] == f"openwebui:owner:{file_id}"
    assert first[3]["data"]["message"]["content"] == [{"type": "text", "text": f"![Result](/api/v1/files/{file_id}/content)"}]


def test_history_image_read_reuses_file_permissions_and_internal_auth(monkeypatch, tmp_path):
    from open_webui.routers import agent_runtime

    path = tmp_path / "original.png"
    Image.new("RGB", (3, 2)).save(path)
    record = FileModel(id="input", user_id="owner", filename="original.png", path=str(path), meta={"content_type": "image/png"}, created_at=0, updated_at=0)
    auth = Mock()
    monkeypatch.setattr(agent_runtime, "_runtime_auth", auth)
    monkeypatch.setattr(history.Users, "get_user_by_id", lambda user_id: SimpleNamespace(id=user_id, role="user"))
    monkeypatch.setattr(history.Files, "get_file_by_id", lambda _id: record)
    monkeypatch.setattr(history.Storage, "get_file", lambda value: value)
    monkeypatch.setattr(history, "has_access_to_file", lambda *_args: False)
    response = asyncio.run(history.read_history_image("owner", "input", "Bearer runtime"))
    assert response.path == path
    assert response.media_type == "image/png"
    auth.assert_called_once_with(authorization="Bearer runtime", x_agent_runtime_token=None)
    with pytest.raises(HTTPException) as forbidden:
        asyncio.run(history.read_history_image("other-user", "input", "Bearer runtime"))
    assert forbidden.value.status_code == 404
    auth.side_effect = HTTPException(status_code=401)
    with pytest.raises(HTTPException) as unauthenticated:
        asyncio.run(history.read_history_image("owner", "input", None))
    assert unauthenticated.value.status_code == 401


def test_browser_cannot_supply_native_history_over_rpc():
    request = Request(
        {"type": "http", "method": "POST", "path": "/api/session/importHistory", "headers": [], "query_string": b""},
        receive=AsyncMock(return_value={
            "type": "http.request",
            "body": json.dumps({
                "type": "client-request", "rpcId": "import-history", "method": "session/importHistory",
                "payload": {"args": {"request": {"sessionId": "owned", "events": []}}},
            }).encode(),
        }),
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            dsh_web._proxy_http(
                request,
                "api/session/importHistory",
                SimpleNamespace(id="owner"),
            )
        )
    assert error.value.status_code == 403
    assert not dsh_web._scoped_websocket_text_allowed(
        json.dumps(
            {
                "method": "session.importHistory",
                "payload": {"sessionId": "owned", "events": []},
            }
        ),
        "owned",
    )


@pytest.mark.asyncio
async def test_opening_a_bound_chat_does_not_wait_for_a_workspace_rebind(route, monkeypatch):
    context = route.binding.return_value
    route.metadata.return_value = context.chat
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", Mock(return_value=context))
    user = SimpleNamespace(id="owner", role="user")
    lock = asyncio.Lock()
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {(id(asyncio.get_running_loop()), "owner", "old-image"): lock})
    async with lock:  # A folder move of this chat is in flight.
        opened = await asyncio.wait_for(history.import_history(SimpleNamespace(), "old-image", user), timeout=0.5)
    assert opened["id"] == "old-image" and "imported" not in opened


def test_a_legacy_import_tells_the_host_to_restart_its_early_frame(route):
    assert invoke()["imported"] is True
