import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import anyio
import pytest
from aiohttp import web

from open_webui.models.agents import AgentRunNotFound
from open_webui.routers import agents as relay


def test_raw_anthropic_search_empty_arguments_are_diagnosed_without_logging_content(caplog):
    capture = relay._AnthropicSearchCapture("request-17")
    def event(kind, index, **fields):
        packet = 'data: ' + json.dumps(dict(type=kind, index=index, **fields)) + '\n\n'
        capture.feed(packet[:15])
        capture.feed(packet[15:])

    for index, (name, opening) in enumerate([
        ("web_search", {}), ("web_search", {"queries": ["private-text"]}),
        ("web_fetch", {}), ("web_search", {}), ("web_search", {}),
    ]):
        event("content_block_start", index, content_block={"type": "tool_use", "name": name, "input": opening})
    for index, fragments in enumerate([[" { ", " }"], ["{}"], ["{}"], ['{"queries":', '["private-text"]}'], []]):
        for fragment in fragments:
            event("content_block_delta", index, delta={"type": "input_json_delta", "partial_json": fragment})
        event("content_block_stop", index)
    assert [record.getMessage() for record in caplog.records if record.name == relay.__name__] == [
        "Anthropic web_search received empty upstream input request_id=request-17 deltas=empty_object",
        "Anthropic web_search received empty upstream input request_id=request-17 deltas=no_arguments",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["asyncio", "anyio", "payload"])
async def test_deleted_run_cleanup_preserves_cancellation_or_transport_failure(monkeypatch, ending):
    reading = asyncio.Event()
    failure = aiohttp.ClientPayloadError("truncated body")
    attempts = []

    class Upstream:
        closed = False

        @property
        def content(self):
            return self

        async def iter_any(self):
            # Keep a partial terminal event so a transport error must remain a
            # transport error instead of becoming a synthetic successful body.
            yield b'data: {"type":"response.completed"'
            reading.set()
            if ending == "payload":
                raise failure
            await asyncio.Event().wait()

        def close(self):
            self.closed = True

    def removed(**receipt):
        attempts.append(receipt)
        raise AgentRunNotFound("Agent run not found")

    monkeypatch.setattr(relay.Agents, "record_usage", removed)
    upstream = Upstream()

    async def consume():
        async for _ in _stream(upstream, relay._ResponsesUsageCapture()):
            pass

    if ending == "asyncio":
        task = asyncio.create_task(consume())
        await reading.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    elif ending == "anyio":
        async with anyio.create_task_group() as group:
            group.start_soon(consume)
            await reading.wait()
            group.cancel_scope.cancel()
    else:
        with pytest.raises(aiohttp.ClientPayloadError) as raised:
            await consume()
        assert raised.value is failure
    assert upstream.closed
    assert len(attempts) == 1


def _stream(upstream, capture):
    return relay._native_relay_stream(
        upstream,
        capture,
        run=SimpleNamespace(id="run", model_id="model", protocol="anthropic-messages"),
        user=SimpleNamespace(id="owner"),
        request_hash="request-hash",
        provider_request_id="new-api-receipt",
        billing_base_url="https://gateway.test/v1",
        model_id="model",
        api_path="/api/v1/agents/relay/messages",
        request_purpose=None,
    )


@pytest.mark.asyncio
async def test_sdk_completion_keeps_upstream_connected_until_http_eof(monkeypatch):
    allow_eof = asyncio.Event()
    observations = []

    async def handle(request):
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"type":"message_stop"}\n\n')
        await allow_eof.wait()
        observations.append(
            request.transport is not None and not request.transport.is_closing()
        )
        await response.write(b": response trailer\n\n")
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_get("/messages", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    record = AsyncMock()
    monkeypatch.setattr(relay, "_record_relay_usage", record)
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"http://127.0.0.1:{runner.addresses[0][1]}/messages"
            ) as upstream:
                stream = _stream(upstream, relay._AnthropicUsageCapture())
                first = await anext(stream)
                assert b"message_stop" in first
                assert observations == []
                closing = asyncio.create_task(stream.aclose())
                await asyncio.sleep(0)
                assert not closing.done()
                allow_eof.set()
                await asyncio.wait_for(closing, 1)
                assert observations == [True]
                record.assert_awaited_once()
                assert (
                    record.call_args.kwargs["provider_request_id"] == "new-api-receipt"
                )
    finally:
        allow_eof.set()
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "capture_type, terminal",
    [
        (relay._RelayUsageCapture, b"data: [DONE]\n\n"),
        (relay._AnthropicUsageCapture, b'data: {"type":"message_stop"}\n\n'),
        (relay._ResponsesUsageCapture, b'data: {"type":"response.completed"}\n\n'),
    ],
)
async def test_completed_stream_has_bounded_cleanup(
    monkeypatch, capture_type, terminal
):
    draining = asyncio.Event()

    class Upstream:
        closed = False

        @property
        def content(self):
            return self

        async def iter_any(self):
            yield terminal
            draining.set()
            await asyncio.Event().wait()

        def close(self):
            self.closed = True

    upstream = Upstream()
    record = AsyncMock()
    monkeypatch.setattr(relay, "_record_relay_usage", record)
    monkeypatch.setattr(relay, "_RELAY_STREAM_DRAIN_SECONDS", 0.01)
    stream = _stream(upstream, capture_type())
    assert await anext(stream) == terminal
    assert not draining.is_set()
    await asyncio.wait_for(stream.aclose(), 0.5)
    assert draining.is_set()
    assert upstream.closed
    record.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancellation", ["asyncio", "anyio"])
@pytest.mark.parametrize("capture_type, first", [
    (relay._AnthropicUsageCapture, b'data: {"type":"message_start","message":{"id":"message","usage":{"input_tokens":7}}}\n\n'),
    (relay._ResponsesUsageCapture, b'data: {"type":"response.created","response":{"id":"response","usage":{"input_tokens":7}}}\n\n'),
])
async def test_stop_closes_incomplete_stream_and_persists_receipt(
    monkeypatch, cancellation, capture_type, first
):
    reading = asyncio.Event()

    class Upstream:
        closed = False

        @property
        def content(self):
            return self

        async def iter_any(self):
            yield first
            reading.set()
            await asyncio.Event().wait()

        def close(self):
            self.closed = True

    upstream = Upstream()
    recorded = []

    async def record(**receipt):
        assert upstream.closed
        await anyio.sleep(0)
        recorded.append(receipt)

    monkeypatch.setattr(relay, "_record_relay_usage", record)

    async def consume():
        async for _ in _stream(upstream, capture_type()):
            pass

    if cancellation == "asyncio":
        task = asyncio.create_task(consume())
        await reading.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        async with anyio.create_task_group() as group:
            group.start_soon(consume)
            await reading.wait()
            group.cancel_scope.cancel()

    assert upstream.closed
    assert len(recorded) == 1
    assert recorded[0]["raw_usage"] == {"input_tokens": 7}
    assert recorded[0]["provider_request_id"] == "new-api-receipt"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure, code", [
    (aiohttp.ServerDisconnectedError("private endpoint"), "upstream_connection_error"),
    (aiohttp.ClientPayloadError("private body"), "upstream_connection_error"),
    (TimeoutError("private timeout"), "upstream_timeout"),
])
@pytest.mark.parametrize("completed", [False, True])
async def test_responses_transport_failure_ends_stream_without_rewriting_completion(
    monkeypatch, failure, code, completed
):
    kind = "response.completed" if completed else "response.created"
    first = ("data: " + json.dumps({
        "type": kind,
        "response": {"id": "response", "usage": {"input_tokens": 7}},
    }) + "\n\n").encode()

    class Upstream:
        closed = False

        @property
        def content(self):
            return self

        async def iter_any(self):
            yield first
            raise failure

        def close(self):
            self.closed = True

    upstream = Upstream()
    record = AsyncMock()
    monkeypatch.setattr(relay, "_record_relay_usage", record)
    body = b"".join([chunk async for chunk in _stream(upstream, relay._ResponsesUsageCapture())])

    assert body.startswith(first)
    assert b"private" not in body
    if completed:
        assert body == first
    else:
        event = json.loads(body.split(b"data: ")[-1])
        assert event["type"] == "error"
        assert event["code"] == code
    assert upstream.closed
    record.assert_awaited_once()
    assert record.call_args.kwargs["raw_usage"] == {"input_tokens": 7}
    assert record.call_args.kwargs["provider_response_id"] == "response"


@pytest.mark.asyncio
async def test_real_responses_stream_reset_produces_terminal_error(monkeypatch):
    allow_reset = asyncio.Event()
    first = b'data: {"type":"response.created","response":{"id":"response"}}\n\n'

    async def handle(request):
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(first)
        await allow_reset.wait()
        request.transport.abort()
        return response

    app = web.Application()
    app.router.add_get("/responses", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    record = AsyncMock()
    monkeypatch.setattr(relay, "_record_relay_usage", record)
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"http://127.0.0.1:{runner.addresses[0][1]}/responses"
            ) as upstream:
                stream = _stream(upstream, relay._ResponsesUsageCapture())
                assert await anext(stream) == first
                allow_reset.set()

                async def finish():
                    return b"".join([chunk async for chunk in stream])

                tail = await asyncio.wait_for(finish(), 1)
                assert json.loads(tail.split(b"data: ")[-1])["code"] == "upstream_connection_error"
                record.assert_awaited_once()
                assert upstream.closed
    finally:
        allow_reset.set()
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", [b"", b"\n"])
async def test_interrupted_terminal_event_is_not_completed_by_transport_error_frame(
    monkeypatch, ending
):
    first = b'data: {"type":"response.completed","response":{"id":"response"}}' + ending
    failure = aiohttp.ClientPayloadError("truncated HTTP body")

    class Upstream:
        closed = False

        @property
        def content(self):
            return self

        async def iter_any(self):
            yield first
            raise failure

        def close(self):
            self.closed = True

    upstream = Upstream()
    record = AsyncMock()
    monkeypatch.setattr(relay, "_record_relay_usage", record)
    stream = _stream(upstream, relay._ResponsesUsageCapture())
    assert await anext(stream) == first
    with pytest.raises(aiohttp.ClientPayloadError) as raised:
        await anext(stream)
    assert raised.value is failure
    assert upstream.closed
    record.assert_awaited_once()
