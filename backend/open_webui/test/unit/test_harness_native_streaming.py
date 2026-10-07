"""Native reply completion must not wait for a second copy of the text stream."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from open_webui.utils import harness_runtime


@pytest.fixture
def executor(monkeypatch):
    emitter = AsyncMock()
    monkeypatch.setattr(harness_runtime, "get_event_emitter", lambda *a, **k: emitter)
    monkeypatch.setattr(harness_runtime, "_LATE_PROMPT_GRACE_SECONDS", 0)
    instance = harness_runtime.HarnessRunExecutor(
        request=SimpleNamespace(),
        run=SimpleNamespace(
            id="run-a", session_id="session-a", harness_session_id="native-a",
            message_id="message-a", chat_id="chat-a", model_id="deepseek-flash",
            protocol="openai-completions", lease_owner=None, lease_generation=0,
        ),
        user=SimpleNamespace(id="user-a"),
        model={},
        form_data={"messages": [{"role": "user", "content": "Write a script"}]},
        metadata={"dsh_native": True},
        client=SimpleNamespace(),
        connection={},
    )
    instance.target_turn = instance.latest_turn = 1
    instance._append_event = AsyncMock()
    instance._checkpoint_context = AsyncMock()
    instance._usage_totals = AsyncMock(return_value={
        "input_tokens": 100, "output_tokens": 2000, "total_cost": 1.05,
    })
    instance._record_usage = AsyncMock(return_value={
        "input_tokens": 100, "output_tokens": 2000,
    })
    return instance


def frame(seq, event_type, data):
    return {
        "type": "event",
        "event": {"seq": seq, "time": 100_000 + seq, "type": event_type,
                  "data": {"turn": 1, "step": 1, **data}},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["completed", "aborted", "error"])
async def test_native_stream_reaches_turn_end_without_mirroring_partial_replies(
    executor, reason
):
    chunks = [f"第 {index} 段。" for index in range(2000)]
    frames = [frame(0, "step/start", {}), {"type": "assistant-stream", "frame": {
        "type": "start", "attemptId": "attempt-a", "turn": 1, "step": 1, "startedAfterSeq": 0, "revision": 1}}]
    frames.extend({"type": "assistant-stream", "frame": {
        "type": "chunk", "attemptId": "attempt-a", "index": index, "revision": index + 2,
        "time": 100_001 + index, "chunk": {"type": "text-delta", "index": 0, "text": text}}}
        for index, text in enumerate(chunks))
    frames.extend([
        frame(2001, "assistant/message", {
            "message": {"id": "reply-a", "role": "assistant",
                        "content": [{"type": "text", "text": "".join(chunks)}]},
            "usage": {"inputTokens": 100, "outputTokens": 2000},
        }),
        frame(2002, "step/end", {}),
        frame(2003, "turn/end", {"reason": {"kind": reason}}),
    ])
    for value in frames:
        executor._stream_queue.put_nowait(("mux", value, None))

    await asyncio.wait_for(executor._consume(), timeout=3)

    assert executor.turn_finished is True
    assert executor.turn_reason == {"kind": reason}
    assert executor.target_turn_end_seq == 2003
    assert len(executor.dsh_event_provenance) == 1
    assert "data" not in next(iter(executor.dsh_event_provenance.values()))
    executor._usage_totals.assert_not_awaited()
    executor.event_emitter.assert_not_awaited()
    executor._record_usage.assert_awaited_once()
    assert executor._checkpoint_context.await_count >= 1
    event_types = [call.args[0] for call in executor._append_event.await_args_list]
    assert event_types == ["provider.started", "assistant.completed", "step.completed", "turn.completed"]
    assert executor.output()[0]["content"][0]["text"] == "".join(chunks)

    if reason == "completed":
        await executor._emit(force=True, done=True, finish_reason="stop")
        executor._usage_totals.assert_awaited_once()
        executor.event_emitter.assert_awaited_once()
        completion = executor.event_emitter.await_args.args[0]
        assert completion["type"] == "chat:completion"
        assert completion["data"]["done"] is True
        assert completion["data"]["content"] == "".join(chunks)
        assert completion["data"]["usage"]["total_cost"] == 1.05
        final = executor._append_event.await_args
        assert final.args[0] == "response.completed"
        assert final.args[1]["content"] == "".join(chunks)


@pytest.mark.asyncio
async def test_public_api_reply_still_streams_before_turn_end(executor):
    executor.metadata = {"api_request": True}
    executor.run.chat_id = None
    await executor._frame("mux", frame(0, "step/start", {}))
    await executor._frame("mux", {"type": "assistant-stream", "frame": {
        "type": "start", "attemptId": "attempt-a", "turn": 1, "step": 1, "startedAfterSeq": 0, "revision": 1}})
    await executor._frame("mux", {"type": "assistant-stream", "frame": {
        "type": "chunk", "attemptId": "attempt-a", "index": 0, "revision": 2,
        "time": 100_001, "chunk": {"type": "text-delta", "index": 0, "text": "Partial answer"}}})

    assert executor.turn_finished is False
    completion = executor.event_emitter.await_args.args[0]
    assert completion["data"]["content"] == "Partial answer"
    assert completion["data"]["done"] is False
    assert any(call.args[0] == "response.delta" for call in executor._append_event.await_args_list)


@pytest.mark.asyncio
async def test_event_envelope_preserves_durable_provenance_without_retaining_payloads(
    executor, monkeypatch
):
    appended = []

    def append_event(*args, **kwargs):
        appended.append((args, kwargs))
        return SimpleNamespace(seq=len(appended))

    monkeypatch.setattr(harness_runtime.Agents, "append_event", append_event)
    monkeypatch.setattr(harness_runtime, "publish_agent_event", AsyncMock())
    executor._append_event = harness_runtime.HarnessRunExecutor._append_event.__get__(executor)
    event = {
        "seq": 10, "time": 123456, "type": "session/title",
        "sourceEventSeqs": [3, 5], "surfaceOp": {"kind": "replace"},
        "ignorable": True, "data": {"title": "A preserved title"},
    }
    await executor._session_event(event)
    await executor._session_event(event)
    assert len(appended) == 1
    args, kwargs = appended[0]
    assert args[2]["title"] == "A preserved title"
    assert args[2]["_harness_event"] == {
        "seq": 10, "time": 123456, "source_event_seqs": [3, 5],
        "surface_op": {"kind": "replace"}, "ignorable": True,
    }
    assert kwargs["source_event_seqs"] == [3, 5]
    assert kwargs["created_at"] == 123456
    assert kwargs["surface_op"] == '{"kind":"replace"}'
    assert kwargs["ignorable"] is True
    assert "data" not in executor.dsh_event_provenance["harness:event:10"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["completed", "aborted", "error"])
async def test_native_run_clears_sidebar_activity_on_every_exit(
    executor, monkeypatch, reason
):
    client = AsyncMock()
    failure = {
        "completed": None,
        "aborted": asyncio.CancelledError(),
        "error": harness_runtime.HarnessRuntimeError("Provider failed"),
    }[reason]
    executor.execute = AsyncMock(return_value={"status": True}, side_effect=failure)
    monkeypatch.setattr(harness_runtime, "connection_for_run", lambda *a: {})
    monkeypatch.setattr(
        harness_runtime, "_harness_worker_for_run",
        AsyncMock(return_value="http://isolated-worker"),
    )
    monkeypatch.setattr(harness_runtime, "harness_worker_headers", lambda: {})
    monkeypatch.setattr(harness_runtime, "HarnessClient", lambda *a: client)
    monkeypatch.setattr(harness_runtime, "HarnessRunExecutor", lambda **kw: executor)
    request = SimpleNamespace(
        state=SimpleNamespace(token=SimpleNamespace(credentials="test-only"))
    )

    async def execute():
        return await harness_runtime.execute_harness_run(
            request=request, run=executor.run, user=executor.user,
            model={}, payload={"form_data": {}}, metadata=executor.metadata,
        )

    if failure is None:
        assert await execute() == {"status": True}
    else:
        with pytest.raises(type(failure)):
            await execute()

    events = [call.args[0] for call in executor.event_emitter.await_args_list]
    assert events[0] == {"type": "chat:active", "data": {"active": True}}
    assert events[-1] == {"type": "chat:active", "data": {"active": False}}
