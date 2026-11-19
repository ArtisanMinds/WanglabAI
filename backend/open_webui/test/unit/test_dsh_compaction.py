import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from open_webui.models.agents import AgentRunConflict
from open_webui.routers import dsh_web
from open_webui.utils import agent_runtime, harness_runtime


def context():
    return dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(id="chat-a", user_id="user-a"),
        session=SimpleNamespace(
            id="session-a",
            chat_id="chat-a",
            user_id="user-a",
            harness_session_id="chat-a",
            project_id=7,
            context_state={"workspace_root": "/home/user/workspace/.projects/7/src"},
        ),
    )


def command_request(agent_id="chat-a", method="commands/execute"):
    return {
        "type": "client-request",
        "rpcId": "compact-rpc",
        "method": method,
        "payload": {"args": {"agentId": agent_id, "line": "/compact", "submittedAttachments": []}},
    }


@pytest.mark.parametrize("method", ["commands/list", "commands/execute"])
@pytest.mark.parametrize("agent_id", ["chat-a", "foreign-chat", ""])
def test_generated_commands_enforce_the_bound_conversation(method, agent_id):
    response = dsh_web._validate_scoped_rpc_envelope(
        context(), command_request(agent_id, method), SimpleNamespace(id="user-a")
    )
    if agent_id == "chat-a":
        assert response is None
    else:
        assert (
            json.loads(response.body)["result"]["error"]["code"] == "session-not-found"
        )


@pytest.mark.asyncio
async def test_unscoped_command_cannot_start_model_execution():
    request = SimpleNamespace(method="POST", headers={}, url=SimpleNamespace(query=""),
        body=AsyncMock(return_value=json.dumps(command_request()).encode()))
    with pytest.raises(HTTPException) as error:
        await dsh_web._proxy_http(request, "api/commands/execute", SimpleNamespace(id="user-a"))
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_generated_compaction_enters_durable_admission_before_proxying(
    monkeypatch,
):
    envelope = command_request()
    request = SimpleNamespace(
        method="POST",
        headers={},
        url=SimpleNamespace(query=""),
        body=AsyncMock(return_value=json.dumps(envelope).encode()),
    )
    result = dsh_web._rpc_ok("compact-rpc", {"queued": True})
    handoff = AsyncMock(return_value=result)
    monkeypatch.setattr(dsh_web, "_handoff_scoped_compaction", handoff)
    monkeypatch.setattr(
        dsh_web,
        "_resolve_target",
        AsyncMock(side_effect=AssertionError("compaction must use the queue")),
    )
    user = SimpleNamespace(id="user-a")
    chat = context()
    response = await dsh_web._proxy_http(
        request, "api/commands/execute", user, context=chat
    )
    assert response is result
    handoff.assert_awaited_once_with(request, user, chat, dsh_web.internal_request(envelope))


@pytest.fixture
def admission(monkeypatch):
    model = {"id": "selected-model", "api_format": "openai-responses"}
    run = SimpleNamespace(
        id="compact-run", status="running", current_turn=1, error=None
    )
    result = {
        "commandId": "cmd-1",
        "result": {"kind": "success", "text": "Compacted history"},
    }
    prepare = Mock(return_value=(run, True))
    enqueue = AsyncMock()
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(
        dsh_web, "_model_for_chat", lambda *_args: ("selected-model", model)
    )
    monkeypatch.setattr(
        dsh_web, "_default_agent_mode", lambda _user: ("code", {"base": "code"})
    )
    monkeypatch.setattr(dsh_web, "ensure_sufficient_credit", Mock())
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", Mock(return_value=None))
    monkeypatch.setattr(dsh_web, "prepare_agent_run", prepare)
    monkeypatch.setattr(dsh_web, "enqueue_local_agent_run", enqueue)
    monkeypatch.setattr(dsh_web, "wait_for_agent_event", AsyncMock())
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_run",
        Mock(side_effect=[run, SimpleNamespace(status="completed", error=None)]),
    )
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_event_by_dedupe_key",
        Mock(return_value=SimpleNamespace(data=result)),
    )
    monkeypatch.setattr(
        dsh_web,
        "_materialize_dsh_draft",
        AsyncMock(side_effect=AssertionError("command cannot create a chat")),
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(local_agent_dispatcher=object())),
        is_disconnected=AsyncMock(return_value=False),
    )
    return request, prepare, enqueue, result


@pytest.mark.asyncio
async def test_compaction_queues_the_selected_model_and_returns_the_settled_command(
    admission,
):
    request, prepare, enqueue, result = admission
    response = await dsh_web._handoff_scoped_compaction(
        request, SimpleNamespace(id="user-a"), context(), command_request()
    )
    assert json.loads(response.body)["result"] == {"ok": True, "value": result}
    queued = prepare.call_args.kwargs
    assert queued["model_id"] == "selected-model"
    assert queued["form_data"] == {
        "model": "selected-model",
        "dsh_command": {"rpcId": "compact-rpc", "line": "/compact"},
    }
    assert queued["metadata"]["harness_session_id"] == "chat-a"
    assert queued["metadata"]["dsh_native"] is True
    assert "parent_message" not in queued["metadata"]
    assert queued["workspace_root"] == "/home/user/workspace/.projects/7/src"
    enqueue.assert_awaited_once_with(request.app, "compact-run")


@pytest.mark.asyncio
async def test_compaction_waits_for_the_previous_run_to_release_the_session(
    admission, monkeypatch
):
    request, prepare, enqueue, result = admission
    previous = SimpleNamespace(id="previous-run", status="running")
    active = Mock(return_value=previous)
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", active)
    get_run = Mock(
        side_effect=[
            previous,
            SimpleNamespace(status="completed"),
            SimpleNamespace(status="completed", error=None),
        ]
    )
    monkeypatch.setattr(dsh_web.Agents, "get_run", get_run)

    async def wait_for_settlement(run_id, **_kwargs):
        assert run_id == "previous-run"
        prepare.assert_not_called()
        enqueue.assert_not_awaited()

    wait = AsyncMock(side_effect=wait_for_settlement)
    monkeypatch.setattr(dsh_web, "wait_for_agent_event", wait)
    user = SimpleNamespace(id="user-a")
    chat = context()
    response = await dsh_web._handoff_scoped_compaction(
        request, user, chat, command_request()
    )
    active.assert_called_once_with(chat, user, "chat-a")
    assert wait.await_count == 2
    prepare.assert_called_once()
    enqueue.assert_awaited_once_with(request.app, "compact-run")
    assert json.loads(response.body)["result"] == {"ok": True, "value": result}


@pytest.mark.asyncio
async def test_disconnecting_before_compaction_admission_keeps_the_previous_run(
    admission, monkeypatch
):
    request, prepare, enqueue, _result = admission
    request.is_disconnected.return_value = True
    monkeypatch.setattr(
        dsh_web,
        "_active_dsh_run_for_context",
        Mock(return_value=SimpleNamespace(id="previous-run", status="running")),
    )
    cancel = Mock()
    monkeypatch.setattr(dsh_web.Agents, "request_cancel", cancel)
    response = await dsh_web._handoff_scoped_compaction(
        request, SimpleNamespace(id="user-a"), context(), command_request()
    )
    assert response.status_code == 499
    prepare.assert_not_called()
    enqueue.assert_not_awaited()
    cancel.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["busy", "credit", "model"])
async def test_compaction_rejects_unavailable_execution_before_enqueuing(
    admission, monkeypatch, failure
):
    request, prepare, enqueue, _result = admission
    if failure == "busy":
        prepare.side_effect = AgentRunConflict(
            "Conversation is busy", code="session-busy"
        )
    elif failure == "credit":
        monkeypatch.setattr(
            dsh_web,
            "ensure_sufficient_credit",
            Mock(side_effect=HTTPException(402, "Insufficient credit")),
        )
    else:
        monkeypatch.setattr(
            dsh_web,
            "_model_for_chat",
            Mock(side_effect=PermissionError("Model is unavailable")),
        )
    response = await dsh_web._handoff_scoped_compaction(
        request, SimpleNamespace(id="user-a"), context(), command_request()
    )
    assert json.loads(response.body)["result"]["ok"] is False
    enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_aborting_the_command_request_cancels_its_owned_run(
    admission, monkeypatch
):
    request, _prepare, _enqueue, _result = admission
    request.is_disconnected.return_value = True
    cancelled = SimpleNamespace(id="compact-run", status="cancelling")
    request_cancel = Mock(return_value=cancelled)
    cancel = AsyncMock()
    monkeypatch.setattr(dsh_web.Agents, "request_cancel", request_cancel)
    monkeypatch.setattr(dsh_web, "cancel_agent_run", cancel)
    response = await dsh_web._handoff_scoped_compaction(
        request, SimpleNamespace(id="user-a"), context(), command_request()
    )
    assert response.status_code == 499
    request_cancel.assert_called_once_with(run_id="compact-run", user_id="user-a")
    cancel.assert_awaited_once_with(None, cancelled)


@pytest.mark.asyncio
async def test_worker_failure_is_returned_without_waiting_for_a_command_result(
    admission, monkeypatch
):
    request, _prepare, _enqueue, _result = admission
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_run",
        Mock(
            return_value=SimpleNamespace(
                status="failed", error={"message": "upstream unavailable"}
            )
        ),
    )
    monkeypatch.setattr(
        dsh_web.Agents, "get_event_by_dedupe_key", Mock(return_value=None)
    )
    response = await dsh_web._handoff_scoped_compaction(
        request, SimpleNamespace(id="user-a"), context(), command_request()
    )
    assert (
        json.loads(response.body)["result"]["error"]["message"]
        == "upstream unavailable"
    )


@pytest.mark.asyncio
async def test_prompt_cannot_attach_to_a_compaction_run():
    response = await dsh_web._forward_active_dsh_prompt(
        SimpleNamespace(),
        SimpleNamespace(id="user-a"),
        context(),
        {"rpcId": "prompt-rpc"},
        SimpleNamespace(config={"dsh_command": "compact"}),
    )
    assert json.loads(response.body)["result"]["error"]["code"] == "agent-busy"


def test_native_command_payload_survives_queueing_without_a_prompt():
    command = {"rpcId": "compact-rpc", "line": "/compact"}
    payload = agent_runtime._minimal_agent_payload(
        model_id="selected-model",
        form_data={"dsh_command": command},
        metadata={"dsh_native": True, "harness_session_id": "chat-a"},
        api_request=False,
    )
    assert payload["form_data"] == {"model": "selected-model", "dsh_command": command}
    assert payload["form_data"]["dsh_command"] is not command
    assert "parent_message" not in payload["metadata"]


@pytest.fixture
def executor(monkeypatch):
    monkeypatch.setattr(
        harness_runtime, "get_event_emitter", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        harness_runtime.Agents, "get_event_by_dedupe_key", Mock(return_value=None)
    )
    run = SimpleNamespace(
        id="compact-run",
        session_id="session-a",
        harness_session_id="chat-a",
        model_id="selected-model",
        protocol="openai-responses",
        config={},
    )
    client = SimpleNamespace(rpc=AsyncMock())
    instance = harness_runtime.HarnessRunExecutor(
        request=SimpleNamespace(),
        run=run,
        user=SimpleNamespace(id="user-a"),
        model={},
        form_data={"dsh_command": {"rpcId": "compact-rpc", "line": "/compact"}},
        metadata={"dsh_native": True},
        client=client,
        connection={},
    )
    for name in (
        "_configure_provider",
        "_session_event",
        "_checkpoint_context",
        "_append_event",
        "_synchronize_harness_epoch",
        "_prepare_harness_session",
        "_cleanup_relay_credentials",
        "_initialize_projection_baseline",
    ):
        setattr(instance, name, AsyncMock())
    instance._usage_totals = AsyncMock(return_value={"input_tokens": 321})
    return instance


def completed_events(kind="success"):
    return [
        {"seq": 10, "type": "turn/end", "data": {}},
        {
            "seq": 11,
            "type": "command/run",
            "data": {"commandId": "cmd-1", "name": "compact"},
        },
        {
            "seq": 12,
            "type": "compaction/start",
            "data": {"compactionId": "summary-1", "sourceCommandId": "cmd-1"},
        },
        {
            "seq": 13,
            "type": "command/done",
            "data": {"commandId": "cmd-1", "kind": kind, "text": "Summary result"},
        },
    ]


@pytest.mark.asyncio
async def test_idle_compaction_uses_a_fresh_route_without_sending_a_prompt(executor):
    events = completed_events()
    execution = {
        "commandId": "cmd-1",
        "result": {"kind": "success", "text": "Summary result"},
    }
    executor._history = AsyncMock(side_effect=[events[:1], events])

    async def rpc(method, payload, **kwargs):
        if method == "session.bindModel":
            assert payload["selection"] is None
            return {"applied": True}
        executor._configure_provider.assert_awaited_once_with("fresh-token")
        assert executor._append_event.call_args.args[0] == "command.dispatched"
        assert method == "commands/execute"
        assert payload == {
            "args": {"agentId": "chat-a", "line": "/compact", "submittedAttachments": []}
        }
        assert kwargs == {"rpc_id": "compact-rpc", "attempts": 1}
        return execution

    executor.client.rpc.side_effect = rpc
    result = await executor.execute("fresh-token")
    assert result["usage"] == {"input_tokens": 321}
    assert executor.client.rpc.await_count == 2
    assert [
        call.args[0]["seq"] for call in executor._session_event.await_args_list
    ] == [11, 12, 13]
    assert executor._append_event.call_args.args == ("command.result", execution)
    executor._cleanup_relay_credentials.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancelling_summary_stops_native_maintenance_and_releases_credentials(
    executor,
):
    executor._history = AsyncMock(return_value=completed_events()[:1])

    async def rpc(method, _payload, **_kwargs):
        if method == "commands/execute":
            raise asyncio.CancelledError
        assert method in {"session.cancel", "session.bindModel"}
        return {}

    executor.client.rpc.side_effect = rpc
    with pytest.raises(asyncio.CancelledError):
        await executor.execute("fresh-token")
    assert [call.args[0] for call in executor.client.rpc.await_args_list] == [
        "commands/execute",
        "session.cancel",
        "session.bindModel",
    ]
    assert not any(
        call.args[0] == "command.result"
        for call in executor._append_event.await_args_list
    )
    executor._cleanup_relay_credentials.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("settled", [True, False])
async def test_recovery_reads_the_logged_command_without_issuing_another_summary(
    executor, monkeypatch, settled
):
    events = completed_events()
    executor._history = AsyncMock(return_value=events if settled else events[:-1])
    monkeypatch.setattr(
        harness_runtime.Agents,
        "get_event_by_dedupe_key",
        Mock(return_value=SimpleNamespace(data={"after_seq": 10})),
    )
    if settled:
        await executor.execute("fresh-token")
        assert executor._append_event.call_args.args[1]["commandId"] == "cmd-1"
    else:
        with pytest.raises(harness_runtime.HarnessRuntimeError, match="interrupted"):
            await executor.execute("fresh-token")
    assert [call.args[0] for call in executor.client.rpc.await_args_list] == [
        "session.bindModel"
    ]
    executor._cleanup_relay_credentials.assert_awaited_once()


@pytest.mark.asyncio
async def test_rejected_summary_returns_the_original_command_error(executor):
    events = completed_events("error")
    executor._history = AsyncMock(side_effect=[events[:1], events])
    execution = {
        "commandId": "cmd-1",
        "result": {"kind": "error", "text": "Summary result"},
    }
    executor.client.rpc.return_value = execution
    with pytest.raises(harness_runtime.HarnessRuntimeError, match="Summary result"):
        await executor.execute("fresh-token")
    assert executor._append_event.call_args.args == ("command.result", execution)
    executor._cleanup_relay_credentials.assert_awaited_once()
