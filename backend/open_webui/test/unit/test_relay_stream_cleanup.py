import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import anyio
import pytest
from aiohttp import web

from open_webui.routers import agents as relay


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
async def test_stop_closes_incomplete_stream_and_persists_receipt(
    monkeypatch, cancellation
):
    reading = asyncio.Event()

    class Upstream:
        closed = False

        @property
        def content(self):
            return self

        async def iter_any(self):
            yield b'data: {"type":"message_start","message":{"id":"message","usage":{"input_tokens":7}}}\n\n'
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
        async for _ in _stream(upstream, relay._AnthropicUsageCapture()):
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
