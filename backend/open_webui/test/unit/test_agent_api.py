import asyncio
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.models.agents import AgentEventModel, AgentRunModel
from open_webui.utils import agent_api


def _run(status="queued", *, error=None):
    return AgentRunModel(
        id="run-1",
        session_id="session-1",
        user_id="user-1",
        harness_session_id="harness-1",
        message_id="chatcmpl-1",
        model_id="model-1",
        protocol="openai-completions",
        status=status,
        task_id="task-1",
        current_turn=1,
        current_step=0,
        cancel_requested=status == "cancelled",
        lease_generation=0,
        config={},
        error=error,
        created_at=1_000,
        updated_at=1_000,
    )


def _event(seq, event_type, data=None):
    return AgentEventModel(
        event_id=f"event-{seq}",
        session_id="session-1",
        run_id="run-1",
        message_id="chatcmpl-1",
        seq=seq,
        version=1,
        type=event_type,
        data=data or {},
        created_at=1_000 + seq,
    )


class _Request:
    def __init__(self, disconnected=False):
        self.disconnected = disconnected
        self.app = SimpleNamespace(state=SimpleNamespace(redis=object()))

    async def is_disconnected(self):
        return self.disconnected


@pytest.mark.asyncio
async def test_queued_wait_checks_status_before_polling_events(monkeypatch):
    statuses = iter([_run("queued"), _run("running")])
    event_calls = 0

    def get_run(_run_id):
        return next(statuses)

    def list_events(*_args, **_kwargs):
        nonlocal event_calls
        event_calls += 1
        return [
            _event(0, "run.queued"),
            _event(
                1,
                "response.completed",
                {
                    "content": "done",
                    "usage": {"input_tokens": 3, "output_tokens": 2},
                },
            ),
        ], False

    async def no_wait(_request, _delay):
        return None

    monkeypatch.setattr(agent_api.Agents, "get_run", get_run)
    monkeypatch.setattr(agent_api.Agents, "list_events", list_events)
    monkeypatch.setattr(agent_api, "_wait_for_poll", no_wait)

    result = await agent_api._wait_for_response(_Request(), _run())

    assert result.content == "done"
    assert "total_tokens" not in result.usage
    assert event_calls == 1


@pytest.mark.asyncio
async def test_disconnect_detaches_without_cancelling_durable_run(monkeypatch):
    run = _run("queued")

    def unexpected_cancel(*_args, **_kwargs):
        raise AssertionError("a disconnected consumer must not cancel the durable run")

    monkeypatch.setattr(agent_api.Agents, "request_cancel", unexpected_cancel)

    with pytest.raises(asyncio.CancelledError):
        await agent_api._wait_for_response(_Request(disconnected=True), run)


@pytest.mark.asyncio
async def test_stream_usage_is_emitted_as_an_empty_choices_tail_chunk(monkeypatch):
    run = _run("completed")
    monkeypatch.setattr(
        agent_api.Agents,
        "list_events",
        lambda *_args, **_kwargs: (
            [
                _event(
                    1,
                    "response.completed",
                    {
                        "content": "done",
                        "reasoning_content": "checked",
                        "usage": {
                            "input_tokens": 10,
                            "cache_read_tokens": 4,
                            "output_tokens": 3,
                        },
                    },
                )
            ],
            False,
        ),
    )

    chunks = [
        chunk
        async for chunk in agent_api._stream_response(
            _Request(), run, "model-1", include_usage=True
        )
    ]
    payloads = [
        json.loads(chunk.removeprefix("data: ").strip())
        for chunk in chunks
        if chunk.startswith("data: {")
    ]

    assert payloads[-2]["choices"][0]["finish_reason"] == "stop"
    assert "usage" not in payloads[-2]
    assert payloads[-1]["choices"] == []
    assert payloads[-1]["usage"]["prompt_tokens_details"]["cached_tokens"] == 4
