from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from open_webui.models.agents import Agents
from open_webui.models.chats import ChatModel, ChatTitleIdResponse, Chats
from open_webui.routers import chats, dsh_web
from open_webui.utils.auth import get_current_user
from open_webui.utils.conversation_snapshot import native_conversation_messages


def entry(seq, kind, data, **extra):
    return {
        "event": {"seq": seq, "time": 1000 + seq, "type": kind, "data": data, **extra}
    }


@pytest.fixture
def inspection(monkeypatch):
    app = FastAPI()
    app.include_router(chats.router)
    app.state.redis = None
    identity = SimpleNamespace(id="admin", role="admin")
    app.dependency_overrides[get_current_user] = lambda: identity
    monkeypatch.setattr(chats, "ENABLE_ADMIN_CHAT_ACCESS", True)
    chat = ChatModel(
        id="chat",
        user_id="owner",
        title="Latest title",
        created_at=1,
        updated_at=2,
        archived=False,
        chat={"wangh_surface": "dsh", "harness_session_id": "native"},
    )
    session = SimpleNamespace(
        id="agent-session", user_id="owner", project_id=None, agent_preset="work",
        harness_session_id="native",
        context_state={"harness_worker_url": "http://assigned"},
    )
    owner = Mock(side_effect=lambda id: "owner" if id == "chat" else None)
    monkeypatch.setattr(Chats, "get_chat_owner_id", owner)
    monkeypatch.setattr(
        Chats, "get_chat_metadata_by_id_and_user_id", Mock(
            side_effect=lambda chat_id, user_id: chat if chat_id == "chat" and user_id == "owner" else None
        )
    )
    monkeypatch.setattr(Agents, "get_session_by_chat", Mock(return_value=session))
    monkeypatch.setattr(
        chats, "assigned_harness_worker", lambda context: context["harness_worker_url"]
    )
    monkeypatch.setattr(
        chats, "select_harness_worker", lambda _id, *, assigned_worker: assigned_worker
    )
    monkeypatch.setattr(
        chats, "harness_worker_headers", lambda: {"X-Route-Key": "private"}
    )
    rpc = AsyncMock(
        return_value={
            "events": [
                entry(
                    12,
                    "user/message",
                    {
                        "id": "question",
                        "source": {"kind": "user"},
                        "content": [{"type": "text", "text": "Newest question"}],
                    },
                ),
                entry(
                    13,
                    "assistant/message",
                    {
                        "turn": 3,
                        "step": 1,
                        "message": {
                            "id": "answer",
                            "source": {"kind": "model", "model": "gpt"},
                            "content": [{"type": "text", "text": "Newest answer"}],
                        },
                    },
                ),
            ],
            "hasMore": True,
        }
    )
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    with TestClient(app) as client:
        yield client, identity, rpc, owner, chat


def test_inspection_reads_latest_native_history_from_its_assigned_worker(inspection):
    client, _, rpc, _, _ = inspection
    response = client.get("/admin/chat")
    assert response.status_code == 200
    result = response.json()
    assert result["title"] == "Latest title"
    assert [message["content"] for message in result["messages"]] == [
        "Newest question",
        "Newest answer",
    ]
    assert result["next_cursor"] == 12
    assert response.headers["cache-control"] == "no-store"
    target, method, params = rpc.await_args.args
    assert target.base_url == "http://assigned/agent"
    assert method == "session.history"
    assert params == {"sessionId": "native", "maxMessages": 30}
    assert "private" not in response.text


def test_native_viewer_metadata_does_not_flatten_or_load_history(inspection):
    client, _, rpc, _, _ = inspection
    response = client.get("/admin/chat", params={"native": True})
    assert response.status_code == 200
    assert response.json()["native_surface"] == "/api/v1/chats/admin/chat/dsh/"
    rpc.assert_not_awaited()


def test_native_inspection_preserves_tool_views_compaction_and_projections(inspection):
    client, _, rpc, _, _ = inspection
    history = {
        "events": [
            entry(12, "tool/call", {"turn": 1, "step": 2, "callId": "read", "name": "read", "arguments": "{}"}),
            entry(13, "compaction/summary", {"summaryEventSeq": 11}),
        ],
        "projections": {"asOfSeq": 13, "values": {"sessionStats": {"turns": 3}}},
        "hasMore": True,
    }
    history["events"][0]["view"] = {"type": "terminal", "title": "Read source"}
    rpc.return_value = history
    response = client.post("/admin/chat/dsh/api/session.history", json={
        "type": "client-request", "rpcId": "history", "method": "session.history",
        "payload": {"sessionId": "native", "maxMessages": 50},
    })
    assert response.status_code == 200
    assert response.json()["result"]["value"] == history
    assert rpc.await_args.args[1:] == ("session.history", {"sessionId": "native", "maxMessages": 50})
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("method", [
    "session.prompt", "session.create", "session.fork", "session.selectModel", "session.editAssistantText", "tool.select",
    "commands/execute", "settings.update", "host.createDirectory", "subagent.prompt",
])
def test_native_inspection_denies_writes_before_worker_access(inspection, method):
    client, _, rpc, _, _ = inspection
    response = client.post(f"/admin/chat/dsh/api/{method}", json={
        "type": "client-request", "rpcId": "write", "method": method,
        "payload": {"sessionId": "native"},
    })
    assert response.status_code == 403
    rpc.assert_not_awaited()


@pytest.mark.parametrize("method,payload", [
    ("session.history", {"sessionId": "other"}),
    ("session.attachment", {"sessionId": "other", "attachmentId": "image"}),
    ("host.readFile", {"sessionId": "other", "path": "secret.txt"}),
    ("subagent.history", {"parentSessionId": "other", "childSessionId": "child", "mode": "one-shot"}),
])
def test_native_inspection_rejects_a_different_session(inspection, method, payload):
    client, _, rpc, _, _ = inspection
    response = client.post(f"/admin/chat/dsh/api/{method}", json={
        "type": "client-request", "rpcId": "other", "method": method, "payload": payload,
    })
    assert response.status_code == 404
    rpc.assert_not_awaited()


def test_native_inspection_lists_only_the_bound_chat_without_worker_catalog_scan(inspection, monkeypatch):
    client, _, rpc, _, _ = inspection
    monkeypatch.setattr(Agents, "has_active_run_for_chat", lambda chat_id: True)
    response = client.post("/admin/chat/dsh/api/session.list", json={
        "type": "client-request", "rpcId": "list", "method": "session.list", "payload": {},
    })
    items = response.json()["result"]["value"]["items"]
    assert len(items) == 1
    assert items[0]["sessionId"] == "native"
    assert items[0]["running"] is True
    rpc.assert_not_awaited()


def test_native_inspection_event_stream_excludes_other_users_and_global_frames():
    import json
    from open_webui.utils.admin_chat_inspection import inspection_event_allowed

    assert inspection_event_allowed(json.dumps({"payload": {"type": "session/event", "sessionId": "native"}}), "native")
    assert not inspection_event_allowed(json.dumps({"payload": {"type": "session/event", "sessionId": "other"}}), "native")
    assert not inspection_event_allowed(json.dumps({"payload": {"type": "host/remote-event", "args": ["other"]}}), "native")
    assert not inspection_event_allowed("not-json", "native")


@pytest.mark.parametrize("method,payload,expected", [
    ("credentials.describe", {"refs": ["PRIVATE_KEY"]}, {"credentials": {}}),
    ("dynamicCordisRunner/inventory", [], []),
    ("dynamicCordisRunner/syncInspectManifest", [[{"id": "browser-inspect"}]], None),
])
def test_inspection_bootstrap_does_not_read_credentials_or_modify_worker(inspection, method, payload, expected):
    client, _, rpc, _, _ = inspection
    response = client.post(f"/admin/chat/dsh/api/{method}", json={
        "type": "client-request", "rpcId": "bootstrap", "method": method, "payload": payload,
    })
    assert response.status_code == 200
    assert response.json()["result"] == {"ok": True, "value": expected}
    rpc.assert_not_awaited()


def test_inspection_download_uses_the_inspected_owner(inspection, monkeypatch):
    from open_webui.utils import admin_chat_inspection
    from fastapi import Response

    client, _, rpc, _, _ = inspection
    owner = SimpleNamespace(id="owner", role="user")
    monkeypatch.setattr(admin_chat_inspection.Users, "get_user_by_id", lambda user_id: owner)
    download = AsyncMock(return_value=Response(b"original bytes"))
    monkeypatch.setattr(dsh_web, "download_dsh_chat_workspace_file", download)
    response = client.get("/admin/chat/dsh/_wangh/workspace/download", params={"path": "result.docx"})
    assert response.content == b"original bytes"
    assert download.await_args.args[1:] == ("chat", owner)
    rpc.assert_not_awaited()


def test_regular_users_cannot_open_the_native_inspection_transport(inspection):
    client, identity, rpc, owner, _ = inspection
    identity.role = "user"
    assert client.get("/admin/chat/dsh/").status_code == 401
    assert client.post("/admin/chat/dsh/api/session.history", json={}).status_code == 401
    owner.assert_not_called()
    rpc.assert_not_awaited()


def test_search_preview_reads_owned_native_history_without_admin_access(inspection, monkeypatch):
    client, identity, rpc, owner, _ = inspection
    identity.id, identity.role = "owner", "user"
    monkeypatch.setattr(chats, "ENABLE_ADMIN_CHAT_ACCESS", False)
    response = client.get("/chat/preview")
    assert response.status_code == 200
    assert [message["content"] for message in response.json()["messages"]] == [
        "Newest question", "Newest answer",
    ]
    assert response.headers["cache-control"] == "no-store"
    owner.assert_not_called()
    assert rpc.await_args.args[1:] == (
        "session.history", {"sessionId": "native", "maxMessages": 30},
    )


def test_search_uses_the_native_viewer_without_loading_or_flattening_history(inspection, monkeypatch):
    client, identity, rpc, _, _ = inspection
    identity.id, identity.role = "owner", "user"
    monkeypatch.setattr(chats, "ENABLE_ADMIN_CHAT_ACCESS", False)
    result = client.get("/chat/preview?native=true").json()
    assert result["native_surface"] == "/api/v1/chats/chat/preview/dsh/"
    assert result["native_binding"]["sessionId"] == "native"
    assert result["native_binding"]["chatId"] == "chat"
    assert result["messages"] == []
    rpc.assert_not_awaited()


def test_owner_preview_keeps_native_events_and_disallows_mutations(inspection, monkeypatch):
    client, identity, rpc, _, _ = inspection
    identity.id, identity.role = "owner", "user"
    monkeypatch.setattr(chats, "ENABLE_ADMIN_CHAT_ACCESS", False)
    value = {"type": "client-request", "rpcId": "preview", "method": "session.history", "payload": {"sessionId": "native", "maxMessages": 500}}
    response = client.post("/chat/preview/dsh/api/session.history", json=value)
    assert response.json()["result"]["value"] == rpc.return_value
    assert rpc.await_args.args[2]["maxMessages"] == 50
    rpc.reset_mock()
    value["method"] = "session.prompt"
    assert client.post("/chat/preview/dsh/api/session.prompt", json=value).status_code == 403
    value["method"], value["payload"]["sessionId"] = "session.history", "someone-else"
    assert client.post("/chat/preview/dsh/api/session.history", json=value).status_code == 404
    rpc.assert_not_awaited()


def test_legacy_search_preview_reuses_import_projection_without_persisting_it(inspection, monkeypatch):
    client, identity, rpc, _, chat = inspection
    identity.id, identity.role = "owner", "user"
    chat.chat = {}
    monkeypatch.setattr(Agents, "get_session_by_chat", lambda *_args: None)
    saved = chat.model_copy(update={"chat": {"messages": [
        {"id": str(index), "role": "user" if index % 2 == 0 else "assistant", "content": f"Message {index}"}
        for index in range(120)
    ]}})
    monkeypatch.setattr(Chats, "get_chat_by_id_and_user_id", lambda *_args, **_kwargs: saved)
    model = client.get("/chat/preview?native=true").json()
    assert model["preview_kind"] == "legacy"
    assert len(model["messages"]) == 30
    assert model["next_cursor"] == 90
    assert "native_binding" not in model
    envelope = {"type": "client-request", "rpcId": "legacy", "method": "session.history", "payload": {"sessionId": "preview:chat", "maxMessages": 20}}
    seen, contents = set(), []
    while True:
        response = client.post("/chat/preview/dsh/api/session.history", json=envelope)
        assert response.status_code == 200
        result = response.json()["result"]["value"]
        page = result["events"]
        for entry in page:
            event = entry["event"]
            assert event["seq"] not in seen
            seen.add(event["seq"])
            if event["type"] in {"user/message", "assistant/message"}:
                message = event["data"].get("message", event["data"])
                contents.append(message["content"][0]["text"])
        if not result["hasMore"]:
            break
        envelope["payload"]["beforeSeq"] = page[0]["event"]["seq"]
    assert len(contents) == 120
    assert set(contents) == {f"Message {index}" for index in range(120)}
    assert "harness_session_id" not in saved.chat
    rpc.assert_not_awaited()


@pytest.mark.parametrize("role", ["admin", "user"])
@pytest.mark.parametrize("path", ["/chat/preview", "/chat/preview?native=true", "/chat/preview/dsh/", "/chat/preview/attachments/image-id"])
def test_search_preview_rejects_other_owners_before_reading_history(inspection, role, path):
    client, identity, rpc, owner, _ = inspection
    identity.role = role
    assert client.get(path).status_code == 404
    owner.assert_not_called()
    Agents.get_session_by_chat.assert_not_called()
    rpc.assert_not_awaited()


def test_search_preview_images_use_the_owned_attachment_route(inspection):
    client, identity, rpc, _, _ = inspection
    identity.id, identity.role = "owner", "user"
    reference = {
        "attachmentId": "image/a", "mediaType": "image/png", "bytes": 5,
        "width": 1, "height": 1, "name": "Photo",
    }
    rpc.return_value = {"events": [entry(1, "user/message", {
        "id": "image-message", "source": {"kind": "user"},
        "content": [{"type": "image", "attachment": reference}],
    })], "hasMore": False}
    result = client.get("/chat/preview").json()
    assert result["messages"][0]["files"][0]["url"] == "/api/v1/chats/chat/preview/attachments/image%2Fa"
    rpc.side_effect = [
        {"events": [entry(1, "user/message", {
            "id": "image-message", "source": {"kind": "user"},
            "content": [{"type": "image", "attachment": reference}],
        })], "hasMore": False},
        {"attachment": reference, "data": "aW1hZ2U="},
    ]
    response = client.get("/chat/preview/attachments/image%2Fa")
    assert response.status_code == 200
    assert response.content == b"image"
    assert rpc.await_args_list[-2].args[1:] == (
        "session.history", {"sessionId": "native", "maxMessages": 500},
    )
    assert rpc.await_args_list[-1].args[1:] == (
        "session.attachment", {"sessionId": "native", "attachment": reference},
    )


def test_earlier_history_uses_the_server_cursor_without_starting_a_session(inspection):
    client, _, rpc, _, _ = inspection
    assert client.get("/admin/chat", params={"before_seq": 12}).status_code == 200
    assert rpc.await_args.args[1:] == (
        "session.history",
        {"sessionId": "native", "maxMessages": 30, "beforeSeq": 12},
    )
    assert client.get("/admin/chat", params={"before_seq": -1}).status_code == 422
    assert rpc.await_count == 1


@pytest.mark.parametrize("path", ["/admin/chat", "/admin/chat/attachments/image-id"])
def test_regular_users_cannot_use_administrator_inspection(inspection, path):
    client, identity, rpc, owner, _ = inspection
    identity.role = "user"
    assert client.get(path).status_code == 401
    owner.assert_not_called()
    rpc.assert_not_awaited()


def test_disabled_access_and_missing_chat_fail_before_any_worker_request(
    inspection, monkeypatch
):
    client, _, rpc, _, _ = inspection
    assert client.get("/admin/missing").status_code == 404
    monkeypatch.setattr(chats, "ENABLE_ADMIN_CHAT_ACCESS", False)
    assert client.get("/admin/chat").status_code == 403
    rpc.assert_not_awaited()


@pytest.mark.parametrize("path", ["/admin/chat", "/chat/preview"])
def test_worker_failure_is_retryable_and_does_not_fall_back_to_stale_legacy_history(
    inspection, path,
):
    client, identity, rpc, _, _ = inspection
    identity.id = "owner"
    rpc.side_effect = RuntimeError("worker unavailable")
    response = client.get(path)
    assert response.status_code == 503
    assert response.json()["detail"] == "Conversation history is unavailable"


def test_native_image_read_is_scoped_to_the_saved_session(inspection):
    client, _, rpc, _, _ = inspection
    reference = {
        "attachmentId": "image-id", "mediaType": "image/png", "bytes": 5,
        "width": 1, "height": 1,
    }
    rpc.side_effect = [
        {"events": [entry(20, "user/message", {
            "id": "image-message", "content": [{"type": "image", "attachment": reference}],
        })], "hasMore": False},
        {"attachment": reference, "data": "aW1hZ2U="},
    ]
    response = client.get("/admin/chat/attachments/image-id")
    assert response.status_code == 200
    assert response.content == b"image"
    assert response.headers["cache-control"] == "private, no-store"
    assert rpc.await_args_list[0].args[1:] == (
        "session.history", {"sessionId": "native", "maxMessages": 500},
    )
    assert rpc.await_args_list[1].args[1:] == (
        "session.attachment", {"sessionId": "native", "attachment": reference},
    )


def test_native_image_read_rejects_an_attachment_not_referenced_by_the_conversation(inspection):
    client, _, rpc, _, _ = inspection
    rpc.return_value = {"events": [], "hasMore": False}
    response = client.get("/admin/chat/attachments/unreferenced-image")
    assert response.status_code == 404
    assert rpc.await_count == 1
    assert rpc.await_args.args[1] == "session.history"


@pytest.mark.parametrize("path", ["/admin/chat", "/chat/preview"])
def test_legacy_chat_keeps_the_saved_active_branch_and_latest_page(
    inspection, monkeypatch, path
):
    client, identity, rpc, _, chat = inspection
    identity.id = "owner"
    chat.chat = {}
    monkeypatch.setattr(Agents, "get_session_by_chat", lambda *_args: None)
    messages = [
        {"id": str(index), "role": "user", "content": f"Message {index}"}
        for index in range(45)
    ]
    saved = chat.model_copy(update={"chat": {"messages": messages}})
    monkeypatch.setattr(Chats, "get_chat_by_id_and_user_id", lambda *_args, **_kwargs: saved)
    result = client.get(path).json()
    assert [message["id"] for message in result["messages"]] == [
        str(index) for index in range(15, 45)
    ]
    assert result["next_cursor"] == 15
    older = client.get(path, params={"before_seq": 15}).json()
    assert len(older["messages"]) == 15
    assert older["next_cursor"] is None
    rpc.assert_not_awaited()


def test_state_refresh_is_owner_scoped_even_for_administrators(inspection, monkeypatch):
    from open_webui import tasks

    client, identity, _, _, _ = inspection
    lookup = Mock(
        return_value=[
            ChatTitleIdResponse(id="own", title="Own title", created_at=1, updated_at=2)
        ]
    )
    active = AsyncMock(return_value=["own"])
    monkeypatch.setattr(Chats, "get_chat_titles_by_ids_and_user_id", lookup)
    monkeypatch.setattr(tasks, "get_active_chat_ids", active)
    response = client.post("/states", json={"chat_ids": ["own", "other", "own"]})
    assert response.status_code == 200
    lookup.assert_called_once_with(["own", "other"], identity.id)
    active.assert_awaited_once_with(None, ["own"])
    assert response.json()["chats"] == [
        {
            "id": "own",
            "title": "Own title",
            "created_at": 1,
            "updated_at": 2,
            "active": True,
        }
    ]
    assert client.post("/states", json={"chat_ids": ["own"] * 257}).status_code == 422


def test_snapshot_includes_partial_reasoning_tools_images_and_recorded_failure():
    events = [
        entry(
            1,
            "assistant/chunk",
            {
                "turn": 1,
                "step": 1,
                "chunk": {"type": "reasoning-delta", "index": 0, "text": "Considering"},
            },
        ),
        entry(
            2,
            "assistant/chunk",
            {
                "turn": 1,
                "step": 1,
                "chunk": {"type": "text-delta", "index": 1, "text": "Partial answer"},
            },
        ),
        entry(
            3,
            "tool/call",
            {
                "turn": 1,
                "step": 1,
                "callId": "call",
                "name": "web_fetch",
                "arguments": "{}",
            },
        ),
        entry(
            4,
            "tool/result",
            {
                "turn": 1,
                "step": 1,
                "message": {
                    "source": {"kind": "tool", "callId": "call"},
                    "content": [
                        {
                            "type": "tool-result",
                            "isError": True,
                            "content": [{"type": "text", "text": "Fetch failed"}],
                        }
                    ],
                },
            },
        ),
        entry(
            5,
            "user/message",
            {
                "id": "image",
                "source": {"kind": "user"},
                "content": [
                    {"type": "image", "attachment": {"attachmentId": "image/a"}}
                ],
            },
        ),
        entry(
            6,
            "assistant/message",
            {
                "turn": 1,
                "step": 1,
                "message": {
                    "id": "compacted",
                    "content": [{"type": "text", "text": "Compaction replacement"}],
                },
            },
            surfaceOp={"op": "replace", "start": 1, "end": 2},
        ),
        entry(
            7,
            "turn/end",
            {
                "turn": 1,
                "reason": {
                    "kind": "error",
                    "error": {"message": "Provider unavailable"},
                },
            },
        ),
    ]
    result = native_conversation_messages("chat", events)
    assert len(result) == 2
    assert result[0]["content"] == "Partial answer"
    assert result[0]["reasoning"] == "Considering"
    assert result[0]["tools"][0]["status"] == "error"
    assert result[0]["tools"][0]["content"] == "Fetch failed"
    assert result[0]["error"]["content"] == "Provider unavailable"
    assert (
        result[1]["files"][0]["url"] == "/api/v1/chats/admin/chat/attachments/image%2Fa"
    )


def test_snapshot_uses_completed_message_and_folds_unfinished_deltas_once():
    events = [
        entry(
            1,
            "assistant/chunk",
            {
                "turn": 1,
                "step": 1,
                "chunk": {"type": "text-delta", "index": 0, "text": "Old partial"},
            },
        ),
        entry(
            2,
            "assistant/message",
            {
                "turn": 1,
                "step": 1,
                "message": {
                    "id": "complete",
                    "content": [{"type": "text", "text": "Final answer"}],
                },
            },
        ),
        entry(
            3,
            "assistant/chunk",
            {
                "turn": 2,
                "step": 1,
                "chunk": {
                    "type": "text-delta",
                    "index": 0,
                    "text": "Discarded attempt",
                },
            },
        ),
        entry(4, "llm/retry", {"turn": 2, "step": 1}),
        entry(
            5,
            "assistant/chunk",
            {
                "turn": 2,
                "step": 1,
                "chunk": {"type": "text-delta", "index": 0, "text": "New "},
            },
        ),
        entry(
            6,
            "assistant/chunk",
            {
                "turn": 2,
                "step": 1,
                "chunk": {"type": "text-delta", "index": 0, "text": "attempt"},
            },
        ),
        entry(
            7,
            "assistant/chunk",
            {
                "turn": 2,
                "step": 1,
                "chunk": {
                    "type": "block-end",
                    "index": 1,
                    "block": {"type": "text", "text": "Second block"},
                },
            },
        ),
    ]
    messages = native_conversation_messages("chat", events)
    assert [message["content"] for message in messages] == [
        "Final answer",
        "New attempt\n\nSecond block",
    ]
    assert [message["done"] for message in messages] == [True, False]


def test_download_reads_all_pages_then_projects_edits_and_omits_protocol(inspection):
    client, identity, rpc, _, chat = inspection
    identity.id = 'owner'
    rpc.side_effect = [
        {'events': [entry(2, 'assistant/text-edit', {'messageSeq': 1, 'message': {'content': [{'type': 'text', 'text': 'Updated **answer**'}]}}), entry(3, 'turn/end', {'turn': 1, 'reason': {'kind': 'completed'}})], 'hasMore': True},
        {'events': [entry(0, 'user/message', {'id': 'u', 'source': {'kind': 'user'}, 'content': [{'type': 'text', 'text': 'Question'}]}), entry(1, 'assistant/message', {'turn': 1, 'step': 1, 'message': {'id': 'a', 'content': [{'type': 'text', 'text': 'Old answer'}]}})], 'hasMore': False},
    ]
    response = client.get('/chat/export')
    assert response.status_code == 200
    assert [message['content'] for message in response.json()['messages']] == ['Question', 'Updated **answer**']
    assert rpc.await_args_list[1].args[2] == {'sessionId': 'native', 'maxMessages': 100, 'beforeSeq': 2}
    assert 'private, no-store' == response.headers['cache-control']
    assert 'assistant/text-edit' not in response.text
    assert 'surfaceOp' not in response.text


def test_download_accepts_history_over_20_mib_without_truncating(inspection):
    client, identity, rpc, _, _ = inspection
    identity.id = 'owner'
    size = 20 * 1024 * 1024 + 1
    body = 'x' * size
    rpc.return_value = {
        'events': [entry(0, 'user/message', {
            'id': 'large-user', 'source': {'kind': 'user'},
            'content': [{'type': 'text', 'text': body}],
        })],
        'hasMore': False,
    }

    response = client.get('/chat/export')

    assert response.status_code == 200
    assert len(response.json()['messages'][0]['content']) == size


def test_download_rejects_stalled_pagination_instead_of_truncating(inspection):
    client, identity, rpc, _, _ = inspection
    identity.id = 'owner'
    response = client.get('/chat/export')
    assert response.status_code == 503
    assert rpc.await_count == 2
    assert 'fully read' in response.json()['detail']


def test_download_rejects_other_owner_before_reading(inspection):
    client, _, rpc, _, _ = inspection
    assert client.get('/chat/export').status_code == 404
    rpc.assert_not_awaited()


def test_download_preserves_legacy_active_branch(inspection, monkeypatch):
    client, identity, rpc, _, chat = inspection
    identity.id = 'owner'
    chat.chat = {'messages': [{'id': 'u', 'role': 'user', 'content': 'Original question'}, {'id': 'a', 'role': 'assistant', 'content': '```py\nprint(1)\n```', 'reasoning_content': 'Check once'}]}
    monkeypatch.setattr(Agents, 'get_session_by_chat', Mock(return_value=None))
    monkeypatch.setattr(Chats, 'get_chat_by_id_and_user_id', Mock(return_value=chat))
    response = client.get('/chat/export')
    assert response.status_code == 200
    assert response.json()['messages'][1]['reasoning'] == 'Check once'
    assert response.json()['messages'][1]['content'] == '```py\nprint(1)\n```'
    rpc.assert_not_awaited()


def test_download_enforces_export_permission(inspection, monkeypatch):
    client, identity, rpc, _, _ = inspection
    identity.id, identity.role = 'owner', 'user'
    client.app.state.config = SimpleNamespace(USER_PERMISSIONS={})
    monkeypatch.setattr(chats, 'has_permission', lambda *args: False)
    assert client.get('/chat/export').status_code == 403
    rpc.assert_not_awaited()


def test_download_refuses_oversized_history_without_partial_content(inspection):
    client, identity, rpc, _, _ = inspection
    identity.id = 'owner'
    rpc.return_value = {'events': [entry(0, 'user/message', {'id': 'u', 'source': {'kind': 'user'}, 'content': [{'type': 'text', 'text': 'x' * (32 * 1024 * 1024)}]})], 'hasMore': False}
    response = client.get('/chat/export')
    assert response.status_code == 413
    assert 'messages' not in response.json()


def test_download_refuses_excess_pages_without_partial_content(inspection):
    client, identity, rpc, _, _ = inspection
    identity.id = 'owner'
    rpc.side_effect = [{'events': [entry(seq, 'ignored/event', {})], 'hasMore': True} for seq in range(201, 0, -1)]
    response = client.get('/chat/export')
    assert response.status_code == 413
    assert rpc.await_count == 200


def test_download_total_deadline_cancels_current_page(inspection, monkeypatch):
    import asyncio
    client, identity, _, _, _ = inspection
    identity.id = 'owner'
    ticks = iter([100, 100, 159.99])
    monkeypatch.setattr(chats, 'time', SimpleNamespace(monotonic=lambda: next(ticks)))
    calls, cancelled = [], []

    async def read_page(*args):
        calls.append(args)
        if len(calls) == 1:
            return {'events': [entry(2, 'ignored/event', {})], 'hasMore': True}
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    monkeypatch.setattr(chats, '_conversation_history_rpc', read_page)
    response = client.get('/chat/export')
    assert response.status_code == 413
    assert len(calls) == 2
    assert cancelled == [True]
    assert 'messages' not in response.json()


def remote(method, request=None, **args):
    return {"type": "client-request", "rpcId": "readonly", "method": method,
        "payload": {"args": {"request": request} if request is not None else args}}


@pytest.mark.parametrize("method,params,expected", [
    ("session/history", {"address": {"kind": "session", "sessionId": "native"}, "maxMessages": 500},
        {"address": {"kind": "session", "sessionId": "native"}, "maxMessages": 50}),
    ("session/page", {"address": {"kind": "session", "sessionId": "native"}, "throughSeq": 42,
        "maxMessages": 500, "turnWindow": {"minMessages": 200, "minTurns": 2}},
        {"address": {"kind": "session", "sessionId": "native"}, "throughSeq": 42,
        "maxMessages": 50, "turnWindow": {"minMessages": 50, "minTurns": 2}}),
    ("session/projections", {"sessionId": "native"}, {"sessionId": "native"}),
])
def test_current_remote_reads_reuse_assigned_worker_and_bound_history(inspection, method, params, expected):
    client, identity, rpc, _, _ = inspection
    identity.id = "owner"
    response = client.post(f"/chat/preview/dsh/api/{method}", json=remote(method, params))
    assert response.status_code == 200
    assert rpc.await_args.args[0].base_url == "http://assigned/agent"
    assert rpc.await_args.args[1:] == (method.replace("/", "."), expected)
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("method", ["session/prompt", "session/create", "session/fork", "session/selectModel",
    "session/editAssistantText", "settings/update", "workspaceFiles/write", "subagents/prompt", "$events/result"])
def test_current_remote_inspection_denies_mutations_before_transport(inspection, method):
    client, identity, rpc, _, _ = inspection
    identity.id = "owner"
    response = client.post(f"/chat/preview/dsh/api/{method}", json=remote(method, {"sessionId": "native"}))
    assert response.status_code == 403
    rpc.assert_not_awaited()


@pytest.mark.parametrize("address", [
    {"kind": "session", "sessionId": "foreign"},
    {"kind": "subagent", "parentSessionId": "foreign", "childSessionId": "child", "mode": "one-shot"},
    {"kind": "subagent", "parentSessionId": "native", "childSessionId": "child", "mode": "invalid"},
])
def test_current_remote_inspection_excludes_cross_chat_addresses(inspection, address):
    client, identity, rpc, _, _ = inspection
    identity.id = "owner"
    response = client.post("/chat/preview/dsh/api/session/history", json=remote("session/history", {"address": address}))
    assert response.status_code == 404
    rpc.assert_not_awaited()


def test_current_remote_list_is_exact_local_and_has_no_agent_capability(inspection, monkeypatch):
    client, identity, rpc, _, _ = inspection
    identity.id = "owner"
    monkeypatch.setattr(Agents, "has_active_run_for_chat", lambda *_: False)
    response = client.post("/chat/preview/dsh/api/session/list", json=remote("session/list", {}))
    assert response.status_code == 200
    result = response.json()["result"]["value"]
    assert len(result["items"]) == 1
    assert result["items"][0]["sessionId"] == "native"
    assert result["items"][0]["agentAvailable"] is False
    rpc.assert_not_awaited()


def test_inspection_reuses_the_static_proxy_for_native_package_assets(inspection, monkeypatch):
    from starlette.responses import Response

    client, identity, _, _, _ = inspection
    identity.id, identity.role = "owner", "user"
    proxy = AsyncMock(return_value=Response(b"font", media_type="font/woff2"))
    monkeypatch.setattr(dsh_web, "_proxy_http", proxy)
    path = "plugins/@deepseek-ai/dsh-client-ui-primitives/assets/vendor/katex/dist/fonts/KaTeX_Main-Regular-c884086c25ce.woff2"
    response = client.get(f"/chat/preview/dsh/{path}")
    assert response.status_code == 200 and response.content == b"font"
    assert proxy.call_args.args[1:] == (path, identity)
    assert client.get("/chat/preview/dsh/plugins/events").status_code == 403
    assert client.get(f"/chat/preview/dsh/{path.replace('assets/vendor', 'assets/%2e%2e')}").status_code == 403
    proxy.assert_awaited_once()


def test_inspection_remote_streams_reuse_native_follow_without_claiming_decisions():
    from open_webui.utils.admin_chat_inspection import InspectionStreams
    streams = InspectionStreams("native", "/workspace")
    def opening(identity, endpoint, args):
        return {"type": "open", "streamId": identity, "endpoint": endpoint, "payload": {"args": args}}
    assert streams.admit(opening("access", "remoteAccess/follow", {}))
    assert not streams.admit(opening("foreign-access", "remoteAccess/follow", {"sessionId": "foreign"}))
    access = streams.filter({"type": "item", "streamId": "access", "value": {"type": "baseline", "owner": True}})["value"]
    assert access["owner"] is False
    global_grant, session_grant = access["grants"]
    assert "remoteAccess/follow" in global_grant["actions"]
    assert session_grant["resource"] == {"kind": "session", "id": "native"}
    assert "session/follow" in session_grant["actions"]
    assert "session/prompt" not in session_grant["actions"]
    assert "job/list" in session_grant["actions"]
    assert "job/follow" not in session_grant["actions"]
    assert "workspaceFiles/changes" in session_grant["actions"]
    request = {"address": {"kind": "session", "sessionId": "native"}, "assistantStream": True,
        "activate": True, "maxMessages": 500, "turnWindow": {"minMessages": 50, "minTurns": 2}}
    assert streams.admit(opening("follow", "session/follow", {"request": request}))
    assert "activate" not in request
    assert request["assistantStream"] is True
    snapshot = {"type": "item", "streamId": "follow", "value": {"type": "snapshot", "records": []}}
    assert streams.filter(snapshot) == snapshot
    assert not streams.admit(opening("foreign", "session/follow", {"request": {
        "address": {"kind": "session", "sessionId": "other"}}}))
    assert not streams.admit(opening("unbounded", "session/follow", {"request": {
        "address": {"kind": "session", "sessionId": "native"}, "maxMessages": 501}}))
    assert not streams.admit(opening("foreign-jobs", "job/list", {"request": {"sessionId": "foreign"}}))
    assert not streams.admit(opening("malformed-jobs", "job/list", {"request": {"sessionId": "native", "jobId": "other"}}))
    assert streams.admit(opening("jobs", "job/list", {"request": {"sessionId": "native"}}))
    roster = {"type": "item", "streamId": "jobs", "value": {"type": "rows", "jobs": [
        {"id": "native-job", "owner": "native"}, {"id": "unowned-job"},
    ]}}
    assert streams.filter(roster) == {**roster, "value": {"type": "rows", "jobs": []}}
    assert streams.admit(opening("files", "workspaceFiles/changes", {"workspaceFileScopeId": "native", "path": "/workspace"}))
    assert not streams.admit(opening("foreign-files", "workspaceFiles/changes", {"workspaceFileScopeId": "other", "path": "/workspace"}))
    assert streams.filter(snapshot) == snapshot
    assert not streams.admit(opening("job", "job/follow", {"request": {"sessionId": "native"}}))
    assert not streams.admit(opening("mutate", "session/prompt", {"request": {"sessionId": "native"}}))
    assert not streams.admit(opening("malformed", "session/follow", []))
    assert streams.admit(opening("events", "$events", {}))
    assert streams.filter({"type": "item", "streamId": "events", "value": {"type": "ready", "clientId": "reader"}})
    frame = {"type": "item", "streamId": "events", "value": {
        "type": "waterfall", "event": "approval/request", "agentId": "native", "eventId": "decision"}}
    assert streams.bypassed_waterfall(frame) == {"clientId": "reader", "eventId": "decision", "outcome": {"kind": "next"}}
    assert streams.filter(frame) is None
    assert streams.pending == {}
    assert streams.admit({"type": "cancel", "streamId": "follow"})
    assert streams.filter({"type": "item", "streamId": "follow", "value": {"type": "snapshot"}}) is None


@pytest.mark.asyncio
async def test_native_inspection_revoked_access_closes_and_reclaims_carrier(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from open_webui.utils import admin_chat_inspection
    cancelled = asyncio.Event()
    started = asyncio.Event()
    owner = SimpleNamespace(id="owner", role="user")
    async def carrier(*args, **kwargs):
        assert isinstance(kwargs["streams"], admin_chat_inspection.InspectionStreams)
        assert kwargs["target"] == "assigned"
        assert kwargs["workspace_user"] is owner
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    monkeypatch.setattr(dsh_web, "_proxy_websocket", carrier)
    monkeypatch.setattr(admin_chat_inspection, "_INSPECTION_ACCESS_CHECK_INTERVAL_SECONDS", 0.001)
    monkeypatch.setattr(admin_chat_inspection.Users, "get_user_by_id", lambda user_id: owner if user_id == owner.id else None)
    def revoke():
        raise HTTPException(404, "Conversation not found")
    websocket = SimpleNamespace(close=AsyncMock())
    await asyncio.wait_for(admin_chat_inspection.inspection_events(websocket, "assigned", "native", "api/remote.mux",
        context=SimpleNamespace(workspace_root="/workspace", chat=SimpleNamespace(user_id=owner.id)),
        user=SimpleNamespace(id="admin", role="admin"), authorize=revoke), 1)
    assert started.is_set() and cancelled.is_set()
    websocket.close.assert_awaited_once_with(code=4403, reason="Conversation access revoked")
