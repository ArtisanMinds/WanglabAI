"""Responses relay owns upstream I/O until completion or downstream disconnect."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import anyio
import pytest
from aiohttp import web
from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware

from open_webui.routers import agents as relay


class DisconnectChannel:
    def __init__(self):
        self.messages = asyncio.Queue()
        self.started = asyncio.Event()
        self.finished = asyncio.Event()
        self.active = 0
        self.cleanup_started = asyncio.Event()
        self.allow_cleanup = None

    async def receive(self):
        self.active += 1
        self.started.set()
        try:
            return await self.messages.get()
        finally:
            self.cleanup_started.set()
            if self.allow_cleanup is not None:
                with anyio.CancelScope(shield=True):
                    await self.allow_cleanup.wait()
            self.active -= 1
            self.finished.set()

    def disconnect(self):
        self.messages.put_nowait({"type": "http.disconnect"})


class Upstream:
    def __init__(self):
        self.status = 200
        self.headers = {"Content-Type": "application/json"}
        self.raw = json.dumps({
            "id": "response-owned",
            "usage": {"input_tokens": 7, "output_tokens": 3},
        }).encode()
        self.closed = False
        self.read_started = asyncio.Event()
        self.read_finished = asyncio.Event()
        self.read_gate = None
        self.read_failure = None

    async def read(self):
        self.read_started.set()
        try:
            if self.read_gate is not None:
                await self.read_gate.wait()
            if self.read_failure is not None:
                raise self.read_failure
            return self.raw
        finally:
            self.read_finished.set()

    @property
    def content(self):
        return self

    async def iter_any(self):
        yield b'data: {"type":"response.completed","response":{"id":"response-owned","usage":{"input_tokens":7,"output_tokens":3}}}\n\n'

    def close(self):
        self.closed = True


class Session:
    def __init__(self, upstream):
        self.upstream = upstream
        self.closed = False
        self.post_started = asyncio.Event()
        self.post_finished = asyncio.Event()
        self.post_gate = None
        self.post_failure = None

    async def post(self, *_args, **_kwargs):
        self.post_started.set()
        try:
            if self.post_gate is not None:
                await self.post_gate.wait()
            if self.post_failure is not None:
                raise self.post_failure
            return self.upstream
        finally:
            self.post_finished.set()


@pytest.fixture
def harness(monkeypatch):
    channel = DisconnectChannel()
    request = Request({"type": "http", "method": "POST", "headers": []}, channel.receive)
    request.state.metadata = {}
    user = SimpleNamespace(id="owner")
    run = SimpleNamespace(id="run", model_id="model", protocol="openai-responses")
    upstream = Upstream()
    session = Session(upstream)
    get_session = AsyncMock(return_value=session)
    record = AsyncMock()
    monkeypatch.setattr(relay, "_relay_run_and_model", AsyncMock(return_value=(run, {}, False)))
    monkeypatch.setattr(relay, "_responses_upstream", AsyncMock(return_value=(
        "https://provider.test/v1", "test-only", {}, "provider-model",
    )))
    monkeypatch.setattr(relay, "get_headers_and_cookies", AsyncMock(return_value=({}, {})))
    monkeypatch.setattr(relay, "_get_relay_http_session", get_session)
    monkeypatch.setattr(relay, "_record_relay_usage", record)

    async def invoke(*, stream=False):
        return await relay._harness_openai_responses_relay(
            request, {"model": "model", "stream": stream}, "run", user,
        )

    return SimpleNamespace(
        channel=channel, upstream=upstream, session=session,
        get_session=get_session, record=record, invoke=invoke,
    )


@pytest.mark.asyncio
async def test_success_preserves_body_and_real_usage_and_joins_watcher(harness):
    harness.upstream.read_gate = asyncio.Event()
    task = asyncio.create_task(harness.invoke())
    await harness.channel.started.wait()
    await harness.upstream.read_started.wait()
    harness.upstream.read_gate.set()
    response = await asyncio.wait_for(task, 1)

    assert response.status_code == 200
    assert response.body == harness.upstream.raw
    assert harness.upstream.closed
    assert not harness.session.closed
    assert harness.channel.finished.is_set()
    assert harness.channel.active == 0
    harness.record.assert_awaited_once()
    assert harness.record.call_args.kwargs["raw_usage"] == {"input_tokens": 7, "output_tokens": 3}
    assert harness.record.call_args.kwargs["provider_response_id"] == "response-owned"


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["post", "read"])
@pytest.mark.parametrize("stop", ["disconnect", "asyncio", "anyio"])
@pytest.mark.parametrize("stream", [False, True])
async def test_stop_cancels_owned_io_and_joins_tasks(harness, stage, stop, stream):
    owned = harness.session if stage == "post" else harness.upstream
    setattr(owned, f"{stage}_gate", asyncio.Event())
    started = getattr(owned, f"{stage}_started")
    finished = getattr(owned, f"{stage}_finished")

    if stop == "anyio":
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lambda: harness.invoke(stream=stream))
            await started.wait()
            await harness.channel.started.wait()
            tasks.cancel_scope.cancel()
    else:
        task = asyncio.create_task(harness.invoke(stream=stream))
        await started.wait()
        await harness.channel.started.wait()
        if stop == "disconnect":
            harness.channel.disconnect()
            response = await asyncio.wait_for(task, 1)
            assert response.status_code == 499
            assert response.body == b""
        else:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)

    assert finished.is_set()
    assert harness.channel.finished.is_set()
    assert harness.channel.active == 0
    assert harness.upstream.closed is (stage == "read")
    assert not harness.session.closed
    harness.record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["post", "read"])
async def test_protocol_failure_preserves_exception_and_joins_watcher(harness, stage):
    owned = harness.session if stage == "post" else harness.upstream
    failure = ValueError("invalid provider response")
    setattr(owned, f"{stage}_failure", failure)

    with pytest.raises(ValueError) as raised:
        await harness.invoke()

    assert raised.value is failure
    assert getattr(owned, f"{stage}_finished").is_set()
    assert harness.channel.active == 0
    assert harness.upstream.closed is (stage == "read")
    assert not harness.session.closed
    harness.record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("stage", ["post", "read"])
@pytest.mark.parametrize("failure, status_code, code", [
    (aiohttp.ServerDisconnectedError("private upstream address"), 502, "upstream_connection_error"),
    (aiohttp.ClientPayloadError("private upstream body"), 502, "upstream_connection_error"),
    (TimeoutError("private upstream timeout"), 504, "upstream_timeout"),
])
async def test_transport_failure_returns_safe_retryable_error_and_joins_watcher(
    harness, stream, stage, failure, status_code, code
):
    owned = harness.session if stage == "post" else harness.upstream
    setattr(owned, f"{stage}_failure", failure)

    response = await harness.invoke(stream=stream)

    assert response.status_code == status_code
    assert json.loads(response.body)["error"]["code"] == code
    assert b"private upstream" not in response.body
    assert getattr(owned, f"{stage}_finished").is_set()
    assert harness.channel.active == 0
    assert harness.upstream.closed is (stage == "read")
    assert not harness.session.closed
    harness.record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [400, 401, 403, 429, 503])
async def test_http_error_body_is_returned_without_invented_usage(harness, status_code):
    harness.upstream.status = status_code
    harness.upstream.raw = b'{"error":"provider unavailable"}'
    response = await harness.invoke()

    assert response.status_code == status_code
    assert response.body == harness.upstream.raw
    assert harness.upstream.closed
    assert harness.channel.active == 0
    harness.record.assert_not_awaited()


@pytest.mark.asyncio
async def test_disconnect_keeps_pending_identity_without_zero_usage(harness):
    harness.upstream.headers[relay.NEW_API_REQUEST_ID_HEADER] = "receipt-owned"
    harness.upstream.read_gate = asyncio.Event()
    task = asyncio.create_task(harness.invoke())
    await harness.upstream.read_started.wait()
    harness.channel.disconnect()
    response = await asyncio.wait_for(task, 1)
    assert response.status_code == 499

    assert harness.upstream.closed
    harness.record.assert_awaited_once()
    receipt = harness.record.call_args.kwargs
    assert receipt["provider_request_id"] == "receipt-owned"
    assert receipt["provider_response_id"] is None
    assert receipt["raw_usage"] == {}
    assert "input_tokens" not in receipt["raw_usage"]
    assert "output_tokens" not in receipt["raw_usage"]
    assert harness.channel.active == 0


@pytest.mark.asyncio
async def test_transport_failure_keeps_pending_identity_without_invented_usage(harness):
    harness.upstream.headers[relay.NEW_API_REQUEST_ID_HEADER] = "receipt-owned"
    harness.upstream.read_failure = aiohttp.ClientPayloadError("truncated HTTP body")

    response = await harness.invoke()

    assert response.status_code == 502
    assert harness.upstream.closed
    harness.record.assert_awaited_once()
    receipt = harness.record.call_args.kwargs
    assert receipt["provider_request_id"] == "receipt-owned"
    assert receipt["provider_response_id"] is None
    assert receipt["raw_usage"] == {}
    assert harness.channel.active == 0


@pytest.mark.asyncio
async def test_repeated_cancellation_still_waits_for_watcher_cleanup(harness):
    harness.channel.allow_cleanup = asyncio.Event()
    harness.upstream.read_gate = asyncio.Event()
    task = asyncio.create_task(harness.invoke())
    await harness.upstream.read_started.wait()
    await harness.channel.started.wait()
    task.cancel()
    await harness.channel.cleanup_started.wait()
    assert not task.done()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    harness.channel.allow_cleanup.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)

    assert harness.upstream.read_finished.is_set()
    assert harness.upstream.closed
    assert harness.channel.active == 0
    harness.record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_sse_handoff_preserves_stream_ownership(harness, stream):
    harness.upstream.headers["Content-Type"] = "text/event-stream"
    response = await harness.invoke(stream=stream)

    assert not harness.upstream.closed
    assert harness.channel.active == 0
    assert harness.channel.finished.is_set()
    body = b"".join([chunk async for chunk in response.body_iterator])
    assert b"response.completed" in body
    assert harness.upstream.closed
    harness.record.assert_awaited_once()
    assert harness.record.call_args.kwargs["raw_usage"] == {"input_tokens": 7, "output_tokens": 3}


@pytest.mark.asyncio
async def test_real_upstream_disconnect_before_headers_returns_502_without_retry(harness):
    requests = []

    async def handle(request):
        requests.append(request)
        request.transport.abort()
        return web.Response()

    app = web.Application()
    app.router.add_post("/v1/responses", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    relay._responses_upstream.return_value = (
        f"http://127.0.0.1:{runner.addresses[0][1]}/v1", "test-only", {}, "provider-model",
    )
    try:
        async with aiohttp.ClientSession() as session:
            harness.get_session.return_value = session
            response = await asyncio.wait_for(harness.invoke(stream=True), 1)
            assert response.status_code == 502
            assert json.loads(response.body)["error"]["code"] == "upstream_connection_error"
            assert len(requests) == 1
            assert harness.channel.active == 0
            harness.record.assert_not_awaited()
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["post", "read"])
async def test_disconnect_closes_real_upstream_socket_during_work(harness, stage):
    work_started = asyncio.Event()
    allow_finish = asyncio.Event()
    transports = []

    async def handle(request):
        transports.append(request.transport)
        response = web.StreamResponse(headers={"Content-Type": "application/json"})
        if stage == "read":
            await response.prepare(request)
            await response.write(b'{"id":')
        work_started.set()
        await allow_finish.wait()
        return response

    async def ping(_request):
        return web.Response(text="healthy")

    app = web.Application()
    app.router.add_post("/v1/responses", handle)
    app.router.add_get("/ping", ping)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base_url = f"http://127.0.0.1:{runner.addresses[0][1]}"
    relay._responses_upstream.return_value = (base_url + "/v1", "test-only", {}, "provider-model")

    async def wait_closed():
        while not transports[0].is_closing():
            await asyncio.sleep(0.001)

    try:
        async with aiohttp.ClientSession() as session:
            harness.get_session.return_value = session
            task = asyncio.create_task(harness.invoke())
            try:
                await asyncio.wait_for(work_started.wait(), 1)
                await harness.channel.started.wait()
                harness.channel.disconnect()
                response = await asyncio.wait_for(task, 1)
                assert response.status_code == 499
                await asyncio.wait_for(wait_closed(), 1)
                assert harness.channel.active == 0
                assert not session.closed
                async with session.get(base_url + "/ping") as response:
                    assert await response.text() == "healthy"
                harness.record.assert_not_awaited()
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    finally:
        allow_finish.set()
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["post", "read"])
async def test_confirmed_disconnect_completes_http_middleware_without_a_server_error(harness, stage):
    """BaseHTTPMiddleware must receive a response after the relay owns a disconnect."""
    owned = harness.session if stage == "post" else harness.upstream
    setattr(owned, f"{stage}_gate", asyncio.Event())
    channel = DisconnectChannel()
    channel.messages.put_nowait({"type": "http.request", "body": b'{"model":"model"}', "more_body": False})
    app = FastAPI()

    @app.post("/relay")
    async def endpoint(request: Request):
        payload = await request.json()
        request.state.metadata = {}
        return await relay._harness_openai_responses_relay(
            request, payload, "run", SimpleNamespace(id="owner"),
        )

    async def passthrough(request, call_next):
        return await call_next(request)

    # The deployed stack has five BaseHTTPMiddleware layers, including redirect.
    for _ in range(5):
        app.add_middleware(BaseHTTPMiddleware, dispatch=passthrough)
    sent = []

    async def send(message):
        sent.append(message)

    task = asyncio.create_task(app({
        "type": "http", "method": "POST", "path": "/relay", "query_string": b"",
        "scheme": "http", "http_version": "1.1", "headers": [],
        "server": ("127.0.0.1", 80), "client": ("127.0.0.1", 12345),
        "asgi": {"version": "3.0", "spec_version": "2.3"},
    }, channel.receive, send))
    try:
        await asyncio.wait_for(getattr(owned, f"{stage}_started").wait(), 1)
        channel.disconnect()
        await asyncio.wait_for(task, 1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert [message["status"] for message in sent if message["type"] == "http.response.start"] == [499]
    assert channel.active == 0
    assert harness.upstream.closed is (stage == "read")
    harness.record.assert_not_awaited()


@pytest.mark.asyncio
async def test_unrelated_runtime_error_is_not_reclassified_as_a_disconnect(harness):
    error = RuntimeError("unrelated provider failure")
    harness.session.post_failure = error
    with pytest.raises(RuntimeError) as failure:
        await harness.invoke()
    assert failure.value is error
