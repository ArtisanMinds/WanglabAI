import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest
from fastapi import HTTPException

from open_webui.routers import dsh_web
from open_webui.utils import agent_runtime, harness_runtime
from open_webui.utils.credit.utils import Credits
from starlette.requests import Request


@pytest.mark.asyncio
async def test_edit_cannot_bypass_the_credit_guard_or_create_a_run(monkeypatch):
    context = SimpleNamespace(chat_id="saved-chat", chat={}, session={}, harness_session_id="session-a", workspace_root="/fixture/workspace")
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_scoped_session_allowed", lambda *args: True)
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *args: None)
    monkeypatch.setattr(dsh_web, "_model_for_chat", lambda *args: ("image-model", {}))
    guard = Mock(side_effect=HTTPException(status_code=403, detail="Insufficient balance"))
    prepare = Mock(side_effect=AssertionError("An unpaid edit must not create a run"))
    monkeypatch.setattr(dsh_web, "ensure_sufficient_credit", guard)
    monkeypatch.setattr(dsh_web, "prepare_agent_run", prepare)
    response = await dsh_web._handoff_scoped_prompt(
        SimpleNamespace(), SimpleNamespace(id="user-a"), context,
        {"type": "client-request", "rpcId": "edit-a", "method": "session.prompt", "payload": {
            "requestId": "edit-a", "sessionId": "session-a", "mode": "queue", "content": [{"type": "text", "text": "edited prompt"}],
        }}, edit_before_seq=0,
    )
    assert b"Insufficient balance" in response.body
    guard.assert_called_once()
    prepare.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [True, False])
async def test_edit_uses_its_authorized_selection_even_before_the_old_route_is_persisted(monkeypatch, allowed):
    context = SimpleNamespace(chat_id="saved-chat", chat={}, session={"model_id": "old-model"},
        harness_session_id="session-a", workspace_root="/fixture/workspace")
    model = {"id": "current-model", "api_type": "responses"}
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_a: {"current-model": model} if allowed else {})
    monkeypatch.setattr(dsh_web, "_scoped_session_allowed", lambda *_a: True)
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_a: None)
    monkeypatch.setattr(dsh_web, "ensure_sufficient_credit", Mock())
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", AsyncMock(return_value=context.workspace_root))
    monkeypatch.setattr(dsh_web, "_default_agent_mode", lambda *_a: ("chat", {"base": "default"}))
    monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_wait_for_prompt_admission", AsyncMock(return_value=dsh_web._rpc_ok("edit-a", {"accepted": True})))
    old_model = Mock(side_effect=AssertionError("The stored route belongs to the previous turn"))
    monkeypatch.setattr(dsh_web, "_model_for_chat", old_model)
    prepare = Mock(return_value=(SimpleNamespace(id="run-a"), False))
    monkeypatch.setattr(dsh_web, "prepare_agent_run", prepare)
    selection = {"provider": "OpenAI", "model": "current-model", "reasoningEffort": "high"}
    response = await dsh_web._handoff_scoped_prompt(
        SimpleNamespace(), SimpleNamespace(id="user-a"), context,
        {"type": "client-request", "rpcId": "edit-a", "method": "session.prompt", "payload": {
            "requestId": "edit-a", "sessionId": "session-a", "mode": "queue",
            "content": [{"type": "text", "text": "Revised"}],
        }}, edit_before_seq=3, edit_selection=selection,
    )
    old_model.assert_not_called()
    if not allowed:
        prepare.assert_not_called()
        assert b"model-unavailable" in response.body
        return
    assert b'"accepted":true' in response.body
    admitted = prepare.call_args.kwargs
    assert admitted["model_id"] == "current-model"
    snapshot = agent_runtime._minimal_agent_payload(
        model_id=admitted["model_id"], form_data=admitted["form_data"], metadata=admitted["metadata"], api_request=False,
    )
    assert snapshot["metadata"]["dsh_edit_model_selection"] == {
        **selection, "provider": dsh_web.managed_dsh_provider_name("current-model"),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["queue", "steer"])
@pytest.mark.parametrize("balance,admitted", [("0.001", False), ("0.002", True)])
async def test_active_prompts_require_the_same_balance_as_new_runs(monkeypatch, mode, balance, admitted):
    context = SimpleNamespace(
        chat_id="saved-chat", chat={}, session={"model_id": "model-a"}, harness_session_id="session-a", workspace_root="/fixture/workspace"
    )
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_scoped_session_allowed", lambda *args: True)
    monkeypatch.setattr(
        dsh_web, "_active_dsh_run_for_context",
        lambda *args: SimpleNamespace(id="run-a", model_id="model-a", status="running"),
    )
    monkeypatch.setattr(dsh_web.Agents, "current_turn_has_ended", Mock(return_value=False))
    monkeypatch.setattr(Credits, "get_credit_by_user_id", Mock(return_value=SimpleNamespace(credit=balance)))
    forward = AsyncMock(return_value=dsh_web._rpc_ok("prompt-a", {"accepted": True}))
    monkeypatch.setattr(dsh_web, "_forward_active_dsh_prompt", forward)
    prepare = Mock(side_effect=AssertionError("An active prompt must not create another run"))
    monkeypatch.setattr(dsh_web, "prepare_agent_run", prepare)
    response = await dsh_web._handoff_scoped_prompt(
        Request({"type": "http", "headers": [(b"accept-language", b"en-US")]}),
        SimpleNamespace(id="user-a"), context,
        {"type": "client-request", "rpcId": "prompt-a", "method": "session.prompt", "payload": {
            "requestId": "prompt-a", "sessionId": "session-a", "mode": mode, "content": [{"type": "text", "text": "continue"}],
        }},
    )
    if admitted:
        forward.assert_awaited_once()
        assert b'"accepted":true' in response.body
    else:
        forward.assert_not_awaited()
        assert b"Insufficient balance" in response.body
    prepare.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('funded', [False, True])
@pytest.mark.parametrize('settling', [False, True])
async def test_empty_continuation_keeps_native_content_and_credit_admission(monkeypatch, funded, settling):
    from open_webui.utils.user_memory import service as memory_service

    context = SimpleNamespace(chat_id='saved-chat', chat={}, session={'model_id': 'model-a'},
        harness_session_id='session-a', workspace_root='/fixture/workspace')
    monkeypatch.setattr(dsh_web, 'ENABLE_AGENT_RUNTIME', True)
    monkeypatch.setattr(dsh_web, '_scoped_session_allowed', lambda *_a: True)
    prior = SimpleNamespace(id='prior', model_id='model-a', status='running') if settling else None
    monkeypatch.setattr(dsh_web, '_active_dsh_run_for_context', lambda *_a: prior)
    monkeypatch.setattr(dsh_web.Agents, 'current_turn_has_ended', Mock(return_value=True))
    monkeypatch.setattr(dsh_web.Agents, 'get_run', Mock(return_value=SimpleNamespace(status='completed')))
    wait = AsyncMock()
    monkeypatch.setattr(dsh_web, 'wait_for_agent_event', wait)
    forward = AsyncMock(side_effect=AssertionError('A completed turn still has the previous browser tools'))
    monkeypatch.setattr(dsh_web, '_forward_active_dsh_prompt', forward)
    monkeypatch.setattr(dsh_web, '_model_for_chat', lambda *_a: ('model-a', {}))
    monkeypatch.setattr(dsh_web, '_prepare_execution_workspace', AsyncMock(return_value=context.workspace_root))
    monkeypatch.setattr(dsh_web, '_default_agent_mode', lambda *_a: ('chat', {'base': 'default'}))
    monkeypatch.setattr(dsh_web, '_materialize_dsh_draft', AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, '_wait_for_prompt_admission', AsyncMock(
        return_value=dsh_web._rpc_ok('continue-a', {'accepted': True})))
    guard = Mock(side_effect=None if funded else HTTPException(403, 'Insufficient balance'))
    monkeypatch.setattr(dsh_web, 'ensure_sufficient_credit', guard)
    prepare = Mock(return_value=(SimpleNamespace(id='run-a'), False))
    monkeypatch.setattr(dsh_web, 'prepare_agent_run', prepare)
    references = AsyncMock(side_effect=AssertionError('Continuation must keep its empty native content'))
    recall = AsyncMock(side_effect=AssertionError('Continuation must not become a new memory prompt'))
    monkeypatch.setattr(dsh_web, '_attach_referenced_conversations', references)
    monkeypatch.setattr(memory_service, 'attach_recalled_memory', recall)
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    response = await dsh_web._handoff_scoped_prompt(request, SimpleNamespace(id='user-a'), context,
        {'type': 'client-request', 'rpcId': 'continue-a', 'method': 'session.prompt', 'payload': {
            'requestId': 'continue-a', 'sessionId': 'session-a', 'mode': 'queue', 'content': [],
        }})
    guard.assert_called_once()
    if funded:
        assert b'"accepted":true' in response.body
        assert prepare.call_args.kwargs['form_data']['dsh_prompt'] == {
            'requestId': 'continue-a', 'mode': 'queue', 'content': [],
        }
    else:
        assert b'Insufficient balance' in response.body
        prepare.assert_not_called()
    assert wait.await_count == int(settling and funded)
    forward.assert_not_awaited()
    references.assert_not_awaited()
    recall.assert_not_awaited()


@pytest.mark.parametrize('content', [None, '', [{'type': 'text', 'text': ' '}], [{}]])
def test_continuation_only_accepts_an_explicit_empty_array(content):
    assert dsh_web._prompt_content(content, allow_empty=True)[2] is not None


@pytest.mark.asyncio
async def test_edit_cannot_turn_an_empty_message_into_continuation(monkeypatch):
    context = SimpleNamespace(harness_session_id='session-a')
    monkeypatch.setattr(dsh_web, '_scoped_session_allowed', lambda *_a: True)
    guard = Mock()
    monkeypatch.setattr(dsh_web, 'ensure_sufficient_credit', guard)
    response = await dsh_web._handoff_scoped_prompt(SimpleNamespace(), SimpleNamespace(id='user-a'), context,
        {'type': 'client-request', 'rpcId': 'edit-a', 'method': 'session.prompt', 'payload': {
            'requestId': 'edit-a', 'sessionId': 'session-a', 'mode': 'queue', 'content': [],
        }}, edit_before_seq=0)
    assert b'bad-request' in response.body
    guard.assert_not_called()


@pytest.mark.asyncio
async def test_enqueue_does_not_acknowledge_before_the_native_inbox_receipt(monkeypatch):
    receipt = None
    run = SimpleNamespace(id="run-a", status="running")
    user = SimpleNamespace(id="user-a")
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    monkeypatch.setattr(dsh_web.Agents, "get_run", Mock(return_value=run))
    monkeypatch.setattr(
        dsh_web.Agents, "get_event_by_dedupe_key", lambda *args, **kwargs: receipt
    )
    entered = asyncio.Event()
    accepted = asyncio.Event()

    async def wait(*args, **kwargs):
        entered.set()
        await accepted.wait()

    monkeypatch.setattr(dsh_web, "wait_for_agent_event", wait)
    response = asyncio.create_task(
        dsh_web._wait_for_prompt_admission(request, user, run, "prompt-a")
    )
    await entered.wait()
    assert not response.done()
    receipt = SimpleNamespace(data={"ok": True})
    accepted.set()
    assert b'"accepted":true' in (await response).body


@pytest.mark.asyncio
async def test_native_attachment_rejection_keeps_its_localizable_reason(monkeypatch):
    error = {
        "code": "attachment-error",
        "message": "This model does not support image input",
        "details": {"reason": "MODEL_DOES_NOT_SUPPORT_IMAGES"},
    }
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_event_by_dedupe_key",
        Mock(return_value=SimpleNamespace(data={"ok": False, "error": error})),
    )
    lookup = Mock(side_effect=AssertionError("receipt already determines admission"))
    monkeypatch.setattr(dsh_web.Agents, "get_run", lookup)
    response = await dsh_web._wait_for_prompt_admission(
        SimpleNamespace(), SimpleNamespace(id="user-a"), SimpleNamespace(id="run-a"), "p"
    )
    assert response.body == dsh_web._rpc_error("p", **error).body
    lookup.assert_not_called()


@pytest.mark.asyncio
async def test_worker_setup_failure_is_returned_before_a_native_turn_exists(monkeypatch):
    monkeypatch.setattr(
        dsh_web.Agents, "get_event_by_dedupe_key", Mock(return_value=None)
    )
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_run",
        Mock(return_value=SimpleNamespace(status="failed", error={"message": "worker unavailable"})),
    )
    response = await dsh_web._wait_for_prompt_admission(
        SimpleNamespace(), SimpleNamespace(id="user-a"), SimpleNamespace(id="run-a"), "p"
    )
    assert b'"ok":false' in response.body
    assert b"worker unavailable" in response.body


@pytest.mark.asyncio
async def test_navigation_during_admission_preserves_the_queued_run(monkeypatch):
    monkeypatch.setattr(
        dsh_web.Agents, "get_event_by_dedupe_key", Mock(return_value=None)
    )
    run = SimpleNamespace(id="run-a", status="queued")
    monkeypatch.setattr(dsh_web.Agents, "get_run", Mock(return_value=run))
    cancel = Mock(side_effect=AssertionError("navigation must not cancel execution"))
    monkeypatch.setattr(dsh_web.Agents, "request_cancel", cancel)
    response = await dsh_web._wait_for_prompt_admission(
        SimpleNamespace(is_disconnected=AsyncMock(return_value=True)),
        SimpleNamespace(id="user-a"), run, "p",
    )
    assert response.status_code == 499
    cancel.assert_not_called()


@pytest.mark.parametrize(
    "content,reason",
    [
        ([{"type": "image", "mediaType": "image/png", "data": "@@"}], "INVALID_IMAGE"),
        ([{"type": "image", "mediaType": "image/svg+xml", "data": "AQ=="}], "UNSUPPORTED_IMAGE_TYPE"),
        ([{"type": "image", "mediaType": "image/png", "data": "AQ=="}] * 21, "TOO_MANY_IMAGES"),
    ],
)
def test_attachment_intake_uses_native_reason_codes(content, reason):
    assert dsh_web._prompt_content(content)[2] == reason


@pytest.mark.parametrize(
    "size,reason",
    [
        (4 * 1024 * 1024, None),
        (50 * 1024 * 1024, None),
        (50 * 1024 * 1024 + 1, "IMAGE_TOO_LARGE"),
    ],
)
def test_attachment_intake_accepts_up_to_twenty_mib(size, reason):
    encoded = base64.b64encode(bytes(size)).decode("ascii")
    content = [{"type": "image", "mediaType": "image/png", "data": encoded}]
    _text, normalized, error = dsh_web._prompt_content(content)
    assert error == reason
    assert normalized == (content if reason is None else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("context", [None, SimpleNamespace(chat_id="fixture-chat")])
async def test_browser_cannot_bind_an_execution_model(context):
    with pytest.raises(HTTPException) as refused:
        await dsh_web._proxy_http(
            SimpleNamespace(method="POST", headers={}, url=SimpleNamespace(query=""), body=AsyncMock(return_value=b'{}')), "api/session.bindModel", SimpleNamespace(id="fixture-user"), context=context
        )
    assert refused.value.status_code == 403


@pytest.fixture
def executor(monkeypatch):
    monkeypatch.setattr(harness_runtime, "get_event_emitter", lambda *a, **k: None)
    title = Mock()
    monkeypatch.setattr(harness_runtime, "_schedule_openwebui_title_task", title)
    monkeypatch.setattr(harness_runtime.Chats, "touch_chat_by_id_and_user_id", Mock())
    payload = agent_runtime._minimal_agent_payload(
        model_id="selected-model",
        form_data={
            "messages": [{"role": "user", "content": "Unused legacy projection"}],
            "dsh_prompt": {
                "rpcId": "prompt-a", "mode": "queue",
                "content": [{"type": "text", "text": "Read my uploads"}],
            },
        },
        metadata={"dsh_native": True, "dsh_unmaterialized_draft": True},
        api_request=False,
    )
    instance = harness_runtime.HarnessRunExecutor(
        request=SimpleNamespace(),
        run=SimpleNamespace(
            id="run-a", session_id="session-a", harness_session_id="chat-a",
            model_id="selected-model", protocol="openai-responses", config={},
            lease_owner=None, lease_generation=0,
            chat_id="chat-a", created_at=100_000,
        ),
        user=SimpleNamespace(id="user-a"), model={},
        form_data=payload["form_data"],
        metadata=payload["metadata"],
        client=SimpleNamespace(rpc=AsyncMock()), connection={},
    )
    for name in (
        "_synchronize_harness_epoch", "_prepare_harness_session", "_configure_provider",
        "_start_streams", "_stop_streams", "_drain_until_subscribed", "_repair_history",
        "_consume", "_checkpoint_context", "_emit", "_refresh_subagent_catalog",
        "_cleanup_relay_credentials", "_append_event",
    ):
        setattr(instance, name, AsyncMock())
    instance._session_tool_definitions = AsyncMock(return_value=[])
    instance._usage_totals = AsyncMock(return_value={})
    return instance, title


@pytest.mark.asyncio
async def test_empty_continuation_reaches_native_http_without_legacy_context(executor, monkeypatch):
    instance, _title = executor
    legacy_message = {
        "role": "user",
        "content": [
            {"type": "text", "text": "Previous message must not be replayed"},
            {"type": "image", "mediaType": "image/png", "data": "iVBORw0KGgo="},
        ],
        "files": [{"type": "workspace_file", "path": "uploads/previous.pdf"}],
    }
    form_data = {
        "dsh_prompt": {
            "requestId": "continue-a", "mode": "queue", "content": [],
            "clientTimeZone": "Asia/Shanghai",
        },
        "messages": [legacy_message],
        "files": legacy_message["files"],
    }
    metadata = {"dsh_native": True, "parent_message": legacy_message}
    prompt = harness_runtime.extract_harness_prompt(form_data, metadata)
    assert prompt.content() == []
    assert prompt.text == "" and prompt.images == () and prompt.files == ()
    snapshot = agent_runtime._minimal_agent_payload(
        model_id=instance.run.model_id, form_data=form_data,
        metadata=metadata, api_request=False,
    )
    received = []

    async def answer(request):
        envelope = await request.json()
        received.append(envelope)
        return web.json_response({
            "rpcId": envelope["rpcId"],
            "result": {"ok": True, "value": {"accepted": True}},
        })

    app = web.Application()
    app.router.add_post("/agent/api/session/prompt", answer)
    async with TestServer(app) as server, ClientSession() as session:
        monkeypatch.setattr(harness_runtime, "_get_harness_http_session", AsyncMock(return_value=session))
        async with harness_runtime.HarnessClient(str(server.make_url("/")), {}) as client:
            continuation = harness_runtime.HarnessRunExecutor(
                request=instance.request, run=instance.run, user=instance.user,
                model=instance.model, form_data=snapshot["form_data"],
                metadata=snapshot["metadata"], client=client, connection={},
            )
            assert await client.rpc(
                "session.prompt", await continuation._native_prompt_payload(),
                rpc_id=continuation.prompt_rpc_id,
            ) == {"accepted": True}
    assert received == [{
        "type": "client-request", "rpcId": "continue-a", "method": "session/prompt",
        "payload": {"args": {"request": {
            "requestId": "continue-a", "sessionId": "chat-a", "mode": "queue",
            "content": [], "clientTimeZone": "Asia/Shanghai",
        }}},
    }]


@pytest.mark.asyncio
async def test_image_run_skips_tool_loading_and_subagent_scan(executor):
    instance, _title = executor
    instance.model = {"is_image_model": True}

    await instance.execute("run-token")

    instance._session_tool_definitions.assert_not_awaited()
    instance._refresh_subagent_catalog.assert_not_awaited()
    tool_calls = [
        call for call in instance.client.rpc.await_args_list
        if call.args[0] == "session.setTools"
    ]
    assert len(tool_calls) == 1
    assert tool_calls[0].args[1]["tools"] == []
    assert "imageExecutor" not in tool_calls[0].args[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("admission", ["active", "queued", "completed"])
async def test_retry_follows_its_admitted_native_work_without_rebinding_tools(executor, admission):
    instance, _title = executor
    instance.run.config = {"attempt_count": 2}
    instance._harness_epoch_unchanged = True
    instance._initialize_projection_baseline = AsyncMock()
    events = [{"seq": 1, "type": "turn/start", "data": {"turn": 1}}]
    if admission == "queued":
        instance._projection("inbox", {"next-turn": [{
            "source": {"rpcId": instance.prompt_rpc_id},
        }]}, 1)
    else:
        events.append({"seq": 2, "type": "user/message", "data": {
            "source": {"rpcId": instance.prompt_rpc_id},
        }})
        if admission == "completed":
            events.append({"seq": 3, "type": "turn/end", "data": {
                "turn": 1, "reason": {"kind": "completed"},
            }})
    instance._history = AsyncMock(return_value=events)
    instance._repair_history = lambda: harness_runtime.HarnessRunExecutor._repair_history(instance)

    async def rpc(method, _payload, **_kwargs):
        assert method not in {"session.setTools", "session.prompt"}
        return {}

    instance.client.rpc.side_effect = rpc
    await instance.execute("run-token")

    instance._configure_provider.assert_awaited_once_with("run-token", preserve_session_binding=True)
    assert instance.prompt_admitted
    assert instance.turn_finished is (admission == "completed")
    assert instance._consume.await_count == (0 if admission == "completed" else 1)
    assert not any(call.args[0] == "prompt.admission" and call.args[1].get("ok") is False
                   for call in instance._append_event.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("candidate", ["fresh", "no-match", "other-queued", "changed-epoch"])
async def test_busy_agent_does_not_authorize_retry_or_clear_native_choices(executor, candidate):
    instance, _title = executor
    instance.run.config = {"attempt_count": 1 if candidate == "fresh" else 2}
    instance._harness_epoch_unchanged = candidate != "changed-epoch"
    instance._initialize_projection_baseline = AsyncMock()
    events = [{"seq": 1, "type": "turn/start", "data": {"turn": 1}}]
    if candidate == "other-queued":
        instance._projection("inbox", {"next-turn": [{"source": {"rpcId": "other-prompt"}}]}, 1)
        events.append({"seq": 2, "type": "user/message", "data": {
            "source": {"rpcId": "other-prompt"},
        }})
    elif candidate == "changed-epoch":
        events.append({"seq": 2, "type": "user/message", "data": {
            "source": {"rpcId": instance.prompt_rpc_id},
        }})
    instance._history = AsyncMock(return_value=events)
    instance._repair_history = lambda: harness_runtime.HarnessRunExecutor._repair_history(instance)

    async def rpc(method, _payload, **_kwargs):
        if method == "session.setTools":
            raise harness_runtime.HarnessRpcError(method, {
                "code": "gateway/internal", "message": "fixture agent already has active work",
            })
        assert method != "session.prompt"
        return {}

    instance.client.rpc.side_effect = rpc
    with pytest.raises(harness_runtime.HarnessRpcError, match="already has active work"):
        await instance.execute("run-token")
    instance._configure_provider.assert_awaited_once_with("run-token")
    instance._consume.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovered_provider_refresh_preserves_live_binding_and_credentials(executor, monkeypatch):
    instance, _title = executor
    instance.request.app = SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        OPENAI_API_BASE_URLS=["https://fixture.test/v1"], OPENAI_API_KEYS=["fixture"],
        OPENAI_API_CONFIGS={},
    )))
    instance.model = {"id": "selected-model", "urlIdx": 0, "provider_family": "openai"}
    instance._settings_namespace = AsyncMock(return_value={"revision": 1})
    monkeypatch.setattr(harness_runtime, "authorized_subagent_child_models", lambda *_: [])
    await harness_runtime.HarnessRunExecutor._configure_provider(
        instance, "fixture-relay-token", preserve_session_binding=True,
    )
    methods = [call.args[0] for call in instance.client.rpc.await_args_list]
    assert methods.count("credentials.set") == 2
    assert methods.count("settings.mutate") == 1
    assert "session.bindModel" not in methods
    credentials = [call.args[1] for call in instance.client.rpc.await_args_list
                   if call.args[0] == "credentials.set"]
    assert all(value["value"] == "fixture-relay-token" for value in credentials)
    assert instance.credential_ref in {value["ref"] for value in credentials}


@pytest.mark.asyncio
async def test_native_image_tool_authorization_is_saved_before_prompt(executor):
    instance, _title = executor

    async def rpc(method, payload, **_kwargs):
        if method == "session.setTools":
            assert payload["imageExecutor"]["runId"] == "run-a"
            assert payload["imageExecutor"]["toolId"] == "builtin:generate_image"
            return {"count": 0, "builtinTools": ["generate_image"]}
        if method == "session.prompt":
            instance._append_event.assert_awaited_once_with(
                "tool.executor.authorization",
                {"session_id": "chat-a", "tools": ["generate_image"]},
                dedupe_key="tools:authorization", ignorable=True,
            )
        return {}

    instance.client.rpc.side_effect = rpc
    await instance.execute("run-token")
    assert "generate_image" in instance.server_tool_names


@pytest.mark.asyncio
@pytest.mark.parametrize("recovered", [False, True])
async def test_title_generation_follows_native_admission_including_recovery(executor, recovered):
    instance, title = executor
    instance.turn_finished = recovered

    def schedule(*args, **kwargs):
        instance._append_event.assert_awaited_once_with(
            "prompt.admission", {"ok": True, "updated_at": 100}, dedupe_key="prompt:admission", ignorable=True
        )
        assert instance.prompt_admitted or instance.turn_finished

    title.side_effect = schedule
    await instance.execute("run-token")
    methods = [call.args[0] for call in instance.client.rpc.await_args_list]
    assert ("session.prompt" in methods) is not recovered
    assert methods[-1] == "session.bindModel"
    assert instance.client.rpc.call_args.args[1] == {
        "sessionId": "chat-a", "owner": "run-a", "selection": None
    }
    title.assert_called_once()
    assert title.call_args.kwargs["messages"] == [
        {"role": "user", "content": "Read my uploads"}
    ]
    assert "messages" not in instance.form_data
    instance._stop_streams.assert_awaited_once()


@pytest.mark.asyncio
async def test_native_admission_updates_chat_activity_before_title_generation(executor):
    instance, title = executor
    touch = harness_runtime.Chats.touch_chat_by_id_and_user_id
    title.side_effect = lambda *args, **kwargs: touch.assert_called_once_with("chat-a", "user-a", 100)

    await instance.execute("run-token")

    touch.assert_called_once_with("chat-a", "user-a", 100)
    instance._cleanup_relay_credentials.assert_awaited_once()


@pytest.mark.asyncio
async def test_existing_native_conversations_check_for_a_missing_title(executor):
    instance, title = executor
    instance.metadata["dsh_unmaterialized_draft"] = False
    await instance.execute("run-token")
    title.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("recovered", [False, True])
async def test_edit_publishes_the_new_history_after_admission(executor, monkeypatch, recovered):
    instance, title = executor
    instance.metadata.update(dsh_unmaterialized_draft=False, dsh_edit_before_seq=0)
    instance.turn_finished = recovered

    def publish(run_id, session_id, **kwargs):
        assert instance.prompt_admitted
        instance._append_event.assert_not_awaited()
        return instance.run

    binding = Mock(side_effect=publish)
    monkeypatch.setattr(harness_runtime.Agents, "bind_harness_session", binding)
    await instance.execute("run-token")
    binding.assert_called_once_with("run-a", "chat-a")
    title.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("before_seq", [1, 9, 25])
async def test_edit_prepares_native_history_without_publishing_it(executor, monkeypatch, before_seq):
    instance, _title = executor
    instance.metadata.update(dsh_unmaterialized_draft=False, dsh_edit_before_seq=before_seq)
    instance.run.config = {
        "harness_session": {"mode": "fork", "source_session_id": "chat-a", "before_seq": before_seq}
    }
    instance.client.headers = {}
    instance.client.rpc.return_value = {"sessionId": "edited-session"}
    instance._create_or_select_harness_session = AsyncMock()

    def bind(run_id, session_id, **kwargs):
        instance.run.harness_session_id = session_id
        return instance.run

    binding = Mock(side_effect=bind)
    monkeypatch.setattr(harness_runtime.Agents, "bind_harness_session", binding)
    await harness_runtime.HarnessRunExecutor._prepare_harness_session(instance)
    instance.client.rpc.assert_awaited_once_with(
        "session.fork", {"sessionId": "chat-a", "atSeq": before_seq - 1},
        rpc_id="agent-run:run-a:session-fork",
    )
    binding.assert_called_once_with("run-a", "edited-session", publish_session=False)
    lookup = Mock()
    monkeypatch.setattr(harness_runtime.Agents, "get_session", lookup)
    await harness_runtime.HarnessRunExecutor._checkpoint_context(instance)
    lookup.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("reject_attachment", [False, True])
async def test_edit_prompt_can_assemble_executor_context_before_publishing_history(executor, monkeypatch, reject_attachment):
    import time
    from open_webui.routers import agent_runtime

    instance, title = executor
    instance.metadata.update(dsh_unmaterialized_draft=False, dsh_edit_before_seq=147, harness_session_id="chat-a")
    run = instance.run
    run.user_id = instance.user.id
    run.status = "running"
    run.cancel_requested = False
    run.lease_owner = "local:fixture"
    run.lease_generation = 1
    run.lease_expires_at = int(time.time() * 1000) + 60_000
    run.config = {"cwd": f"{agent_runtime.AGENT_WORKSPACE_ROOT}/fixture", "harness_session": {
        "mode": "fork", "source_session_id": "chat-a", "before_seq": 147,
    }}
    session = SimpleNamespace(id=run.session_id, user_id=run.user_id,
        current_run_id=run.id, harness_session_id="chat-a")
    instance.client.headers = {}
    instance._prepare_harness_session = lambda: harness_runtime.HarnessRunExecutor._prepare_harness_session(instance)
    instance._create_or_select_harness_session = AsyncMock()
    publications = []
    assembled = []

    def bind(run_id, session_id, *, publish_session=True, **_kwargs):
        assert run_id == run.id
        run.harness_session_id = session_id
        run.config["harness_session"] = {"mode": "continue", "session_id": session_id}
        publications.append(publish_session)
        if publish_session:
            assert assembled == ["edited-child"]
            assert instance.prompt_admitted
            session.harness_session_id = session_id
        return run

    monkeypatch.setattr(harness_runtime.Agents, "bind_harness_session", bind)
    monkeypatch.setattr(agent_runtime.Agents, "get_run", lambda *_a, **_k: run)
    monkeypatch.setattr(agent_runtime.Agents, "get_session", lambda *_a, **_k: session)
    monkeypatch.setattr(agent_runtime.Users, "get_user_by_id", lambda *_a: instance.user)
    monkeypatch.setattr(agent_runtime, "verify_internal_runtime_token", lambda token: token == "fixture-runtime")
    monkeypatch.setattr(agent_runtime, "load_agent_run_payload", lambda _id: {"version": 1, "metadata": instance.metadata})

    async def rpc(method, payload, **_kwargs):
        if method == "session.fork": return {"sessionId": "edited-child"}
        if method == "session.prompt":
            assert session.harness_session_id == "chat-a"
            value = await agent_runtime.resolve_executor_route(
                instance.request, agent_runtime.ExecutorRouteForm(run_id=run.id, context_only=True),
                authorization=None, x_agent_runtime_token="fixture-runtime",
            )
            assembled.append(value["session_id"])
            assert value["cwd"] == run.config["cwd"]
            if reject_attachment:
                raise harness_runtime.HarnessRpcError(method, {
                    "code": "attachment-error", "message": "fixture attachment rejected",
                    "details": {"reason": "MODEL_DOES_NOT_SUPPORT_IMAGES"},
                })
        return {}

    instance.client.rpc.side_effect = rpc
    if reject_attachment:
        with pytest.raises(harness_runtime.HarnessRpcError):
            await instance.execute("fixture-relay")
        assert publications == [False]
        assert session.harness_session_id == "chat-a"
        title.assert_not_called()
    else:
        await instance.execute("fixture-relay")
        assert publications == [False, True]
        assert session.harness_session_id == "edited-child"
        title.assert_called_once()


@pytest.mark.asyncio
async def test_edit_with_no_preceding_event_does_not_fork_the_full_history(executor):
    instance, _title = executor
    instance.run.config = {
        "harness_session": {"mode": "fork", "source_session_id": "chat-a", "before_seq": 0}
    }
    with pytest.raises(harness_runtime.HarnessRuntimeError, match="checkpoint is invalid"):
        await harness_runtime.HarnessRunExecutor._prepare_harness_session(instance)
    instance.client.rpc.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("editing", [False, True])
async def test_attachment_rejection_records_the_original_reason_and_does_not_generate_a_title(executor, monkeypatch, editing):
    instance, title = executor
    if editing:
        instance.metadata["dsh_edit_before_seq"] = 0
    publish = Mock()
    monkeypatch.setattr(harness_runtime.Agents, "bind_harness_session", publish)
    error = {
        "code": "attachment-error", "message": "Model cannot read images",
        "details": {"reason": "MODEL_DOES_NOT_SUPPORT_IMAGES"},
    }

    async def rpc(method, payload, **kwargs):
        if method == "session.prompt":
            raise harness_runtime.HarnessRpcError(method, error)
        return {}

    instance.client.rpc.side_effect = rpc
    with pytest.raises(harness_runtime.HarnessRpcError):
        await instance.execute("run-token")
    instance._append_event.assert_awaited_once_with(
        "prompt.admission", {"ok": False, "error": error},
        dedupe_key="prompt:admission", ignorable=True,
    )
    title.assert_not_called()
    publish.assert_not_called()
    instance._consume.assert_not_awaited()
    instance._stop_streams.assert_awaited_once()
    instance._cleanup_relay_credentials.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("fails_again", [False, True])
async def test_missing_upload_receipts_recover_once_with_the_same_prompt_identity(executor, fails_again):
    instance, title = executor
    old = {"sessionId": "chat-a", "requestId": "prompt-a", "content": [{"type": "file", "receiptId": "old"}]}
    restored = {**old, "content": [{"type": "file", "receiptId": "restored"}]}
    instance._native_prompt_payload = AsyncMock(side_effect=[old, restored])
    prompts = []

    async def rpc(method, payload, **kwargs):
        if method == "session.prompt":
            prompts.append((payload, kwargs["rpc_id"]))
            if len(prompts) == 1 or fails_again:
                raise harness_runtime.HarnessRpcError(method, {
                    "code": "session/attachment-invalid", "message": "File was not uploaded for this session.",
                    "details": {"reason": "FILE_NOT_STAGED"},
                })
        return {}

    instance.client.rpc.side_effect = rpc
    if fails_again:
        with pytest.raises(harness_runtime.HarnessRpcError):
            await instance.execute("run-token")
        instance._consume.assert_not_awaited()
        title.assert_not_called()
    else:
        await instance.execute("run-token")
        assert instance.prompt_admitted
    assert prompts == [(old, instance.prompt_rpc_id), (restored, instance.prompt_rpc_id)]
    assert instance._native_prompt_payload.await_args_list[-1].kwargs == {"restore_files": True}


@pytest.mark.asyncio
async def test_cancellation_during_admission_cancels_native_work_and_releases_its_model(executor):
    instance, title = executor

    async def rpc(method, payload, **kwargs):
        if method == "session.prompt":
            raise asyncio.CancelledError
        return {}

    instance.client.rpc.side_effect = rpc
    with pytest.raises(asyncio.CancelledError):
        await instance.execute("run-token")
    assert [call.args[0] for call in instance.client.rpc.await_args_list][-2:] == [
        "session.cancel", "session.bindModel"
    ]
    instance._append_event.assert_not_awaited()
    title.assert_not_called()
    instance._stop_streams.assert_awaited_once()
    instance._cleanup_relay_credentials.assert_awaited_once()
