import gzip
import json
from types import SimpleNamespace
from unittest.mock import Mock

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from open_webui.routers import dsh_web
from open_webui.routers import chats
from open_webui.utils import admin_chat_inspection
from fastapi import Request


@pytest.mark.asyncio
@pytest.mark.parametrize("compressed", [False, True])
async def test_private_rpc_decodes_json_without_changing_asset_proxy(monkeypatch, compressed):
    """The gateway may compress RPCs even though asset forwarding stays raw."""
    async def respond(request):
        assert request.headers["Accept-Encoding"] == "identity"
        envelope = await request.json()
        assert envelope["method"] == "session/modelCatalog"
        body = json.dumps({"result": {"ok": True, "value": {"items": []}}}).encode()
        headers = {"Content-Type": "application/json"}
        if compressed:
            body = gzip.compress(body)
            headers["Content-Encoding"] = "gzip"
        return web.Response(body=body, headers=headers)

    app = web.Application()
    app.router.add_post("/api/session/modelCatalog", respond)
    async with TestServer(app) as server, dsh_web._new_proxy_session() as session:
        async def get_session():
            return session

        monkeypatch.setattr(dsh_web, "_get_proxy_session", get_session)
        target = dsh_web.DshProxyTarget(
            base_url=str(server.make_url("/")).rstrip("/"),
            headers={}, connection={}, policy_id="test", context_id="test", direct=True,
        )
        assert await dsh_web._target_rpc(
            target, "session.modelCatalog", {}, rpc_id="catalog-test"
        ) == {"items": []}
        assert session.auto_decompress is False


@pytest.mark.asyncio
@pytest.mark.parametrize("limit, expected_status", [(100, 200), (8, 413)])
async def test_terminal_json_limit_applies_after_decompression(monkeypatch, limit, expected_status):
    body = b'{"status":"ready"}'

    async def respond(request):
        assert request.headers["Accept-Encoding"] == "identity"
        return web.Response(body=gzip.compress(body), headers={
            "Content-Type": "application/json", "Content-Encoding": "gzip",
        })

    app = web.Application()
    app.router.add_get("/executor/v1/fs", respond)
    async with TestServer(app) as server, dsh_web._new_proxy_session() as session:
        async def get_session():
            return session

        monkeypatch.setattr(dsh_web, "_get_proxy_session", get_session)
        target = dsh_web.DshProxyTarget(
            base_url=str(server.make_url("/agent")),
            headers={}, connection={}, policy_id="test", context_id="test", direct=True,
        )
        code, content = await dsh_web._terminal_http(
            target, "GET", "executor/v1/fs", "test-session", max_response_bytes=limit,
        )
        assert code == expected_status
        assert content == (body if expected_status == 200 else b"")


@pytest.mark.asyncio
@pytest.mark.parametrize("compressed", [False, True])
async def test_inspection_html_decodes_gateway_gzip_without_changing_asset_proxy(monkeypatch, compressed):
    html = '<html><head></head><body>预览</body></html>'
    async def respond(request):
        assert request.headers["Accept-Encoding"] == "identity"
        body = html.encode()
        headers = {"Content-Type": "text/html; charset=utf-8"}
        if compressed:
            body = gzip.compress(body)
            headers["Content-Encoding"] = "gzip"
        return web.Response(body=body, headers=headers)

    app = web.Application()
    app.router.add_get("/", respond)
    async with TestServer(app) as server, dsh_web._new_proxy_session() as client:
        async def get_session():
            return client
        monkeypatch.setattr(dsh_web, "_get_proxy_session", get_session)
        target = dsh_web.DshProxyTarget(base_url=str(server.make_url("/")).rstrip("/"),
            headers={}, connection={}, policy_id="test", context_id="test", direct=False)
        monkeypatch.setattr(chats, "_conversation_history_target", lambda *_: target)
        monkeypatch.setattr(dsh_web, "_embedded_model_metadata", lambda *_: {})
        rewrite = Mock(return_value=html)
        monkeypatch.setattr(dsh_web, "rewrite_dsh_html", rewrite)
        context = SimpleNamespace(session=SimpleNamespace(preview_only=False),
            workspace_root="/workspace", harness_session_id="native", chat_id="chat")
        monkeypatch.setattr(admin_chat_inspection, "inspection_context", lambda *_: context)
        monkeypatch.setattr(admin_chat_inspection, "inspection_binding", lambda *_: {})
        request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
        response = await admin_chat_inspection.inspection_http(request,
            SimpleNamespace(id="chat", title="Test"), context.session, SimpleNamespace(id="owner"), "")
        assert response.status_code == 200
        assert response.body.decode() == html
        assert "content-encoding" not in response.headers
        assert rewrite.call_args.args[0] == html
        assert rewrite.call_args.kwargs["read_only"] is True
        assert client.auto_decompress is False


@pytest.mark.asyncio
@pytest.mark.parametrize("finish", ["peer", "outer", "error"])
async def test_remote_carrier_reclaims_both_pumps_when_stopped(monkeypatch, finish):
    import asyncio
    from unittest.mock import AsyncMock
    started, release = asyncio.Event(), asyncio.Event()
    entered, reclaimed = [], []
    async def receive(*_args, **_kwargs):
        entered.append("up")
        if len(entered) == 2:
            started.set()
        try:
            await asyncio.Event().wait()
        finally:
            reclaimed.append("up")
    async def send(*_args, **_kwargs):
        entered.append("down")
        if len(entered) == 2:
            started.set()
        try:
            await release.wait()
            if finish == "error":
                raise RuntimeError("reader failed")
        finally:
            reclaimed.append("down")
    monkeypatch.setattr(dsh_web, "_client_to_upstream", receive)
    monkeypatch.setattr(dsh_web, "_upstream_to_client", send)
    upstream = SimpleNamespace(protocol=None, close=AsyncMock())
    client = SimpleNamespace(ws_connect=AsyncMock(return_value=upstream))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=client))
    websocket = SimpleNamespace(headers={}, url=SimpleNamespace(query=""), accept=AsyncMock(), close=AsyncMock())
    context = SimpleNamespace(workspace_root="/workspace", harness_session_id="native", chat_id="chat")
    target = dsh_web.DshProxyTarget(base_url="http://worker/agent", headers={}, connection={},
        policy_id="test", context_id="test", direct=False)
    from open_webui.utils.admin_chat_inspection import InspectionStreams
    carrier = asyncio.create_task(dsh_web._proxy_websocket(websocket, "api/remote.mux", SimpleNamespace(id="owner"),
        context=context, streams=InspectionStreams("native", "/workspace"), target=target))
    await asyncio.wait_for(started.wait(), 1)
    if finish == "outer":
        carrier.cancel()
        with pytest.raises(asyncio.CancelledError):
            await carrier
    else:
        release.set()
        await asyncio.wait_for(carrier, 1)
    assert sorted(reclaimed) == ["down", "up"]
    upstream.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_id, event, delegate", [
    ("other", "approval/request", True),
    ("other", "user-questions/request", True),
    ("mine", "unsupported/request", True),
    ("mine", "approval/request", False),
    ("mine", "user-questions/request", False),
])
async def test_waterfall_delegation_preserves_named_arguments_ownership_and_follow(monkeypatch, agent_id, event, delegate):
    from unittest.mock import AsyncMock
    from open_webui.utils.dsh_scope_wire import ScopedStreams

    delegated = []
    async def result(request):
        payload = (await request.json())["payload"]
        if set(payload) != {"args"}:
            return web.json_response({"result": {"ok": False, "error": {
                "code": "gateway/arguments-invalid", "message": "expected named args",
            }}})
        delegated.append(payload["args"])
        return web.json_response({"result": {"ok": True}})

    app = web.Application()
    app.router.add_post("/api/$events/result", result)
    async with TestServer(app) as server, dsh_web._new_proxy_session() as client:
        async def get_session():
            return client
        monkeypatch.setattr(dsh_web, "_get_proxy_session", get_session)
        target = dsh_web.DshProxyTarget(base_url=str(server.make_url("/")).rstrip("/"),
            headers={}, connection={}, policy_id="test", context_id="test", direct=False)
        streams = ScopedStreams(lambda identity: identity == "mine", "/workspace")
        assert streams.admit({"type": "open", "streamId": "events", "endpoint": "$events", "payload": {"args": {}}})
        assert streams.admit({"type": "open", "streamId": "history", "endpoint": "session/follow", "payload": {"args": {
            "request": {"address": {"kind": "session", "sessionId": "mine"}},
        }}})
        frames = [
            {"type": "item", "streamId": "events", "value": {"type": "ready", "clientId": "reader", "host": {"home": "/host"}}},
            {"type": "item", "streamId": "events", "value": {"type": "waterfall", "agentId": agent_id,
                "event": event, "eventId": "decision"}},
            {"type": "item", "streamId": "history", "value": {"type": "snapshot", "events": []}},
        ]
        async def incoming():
            for frame in frames:
                yield SimpleNamespace(type=dsh_web.aiohttp.WSMsgType.TEXT, data=json.dumps(frame))
        socket = SimpleNamespace(send_text=AsyncMock(), close=AsyncMock())
        await dsh_web._upstream_to_client(socket, incoming(), streams=streams, target=target)
        assert delegated == ([{"clientId": "reader", "eventId": "decision", "outcome": {"kind": "next"}}] if delegate else [])
        delivered = [json.loads(call.args[0]) for call in socket.send_text.call_args_list]
        assert delivered == [{**frames[0], "value": {**frames[0]["value"], "host": {"home": "/workspace"}}},
            *([] if delegate else [frames[1]]), frames[2]]
        assert streams.pending == ({} if delegate else {"decision": "mine"})
        socket.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_main_html_decodes_forced_gzip_and_assets_keep_original_bytes(monkeypatch):
    import threading
    from unittest.mock import AsyncMock
    html = '<html><head></head><body>主对话</body></html>'
    asset = gzip.compress(b'window.bundleLoaded = true;')
    async def root(request):
        assert request.headers["Accept-Encoding"] == "identity"
        return web.Response(body=gzip.compress(html.encode()), headers={
            "Content-Type": "text/html; charset=utf-8", "Content-Encoding": "gzip"})
    async def static(request):
        assert request.headers["Accept-Encoding"] == "identity"
        return web.Response(body=asset, headers={"Content-Type": "text/javascript", "Content-Encoding": "gzip"})
    app = web.Application()
    app.router.add_get("/", root)
    app.router.add_get("/assets/app.js", static)
    async with TestServer(app) as server, dsh_web._new_proxy_session() as session:
        monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=session))
        target = dsh_web.DshProxyTarget(base_url=str(server.make_url("/")).rstrip("/"),
            headers={}, connection={}, policy_id="test", context_id="test", direct=False)
        monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(return_value=target))
        rewrite = Mock(return_value=html)
        monkeypatch.setattr(dsh_web, "rewrite_dsh_html", rewrite)
        request_thread = threading.get_ident()
        metadata_threads = []
        def metadata(*_):
            metadata_threads.append(threading.get_ident())
            return {}
        monkeypatch.setattr(dsh_web, "_embedded_model_metadata", metadata)
        monkeypatch.setattr(dsh_web, "_workspace_binding_payload", metadata)
        context = SimpleNamespace(terminal_context_id="chat", harness_session_id="native", session=SimpleNamespace(),
            workspace_root="/workspace", storage_namespace="test", chat_id="chat", chat=SimpleNamespace(title="Test"))
        def request(path):
            return Request({"type": "http", "method": "GET", "path": path,
                "headers": [], "scheme": "http", "server": ("test", 80), "query_string": b""})
        response = await dsh_web._proxy_http(request("/"), "", SimpleNamespace(id="owner"), context=context)
        assert response.body.decode() == html
        assert "content-encoding" not in response.headers
        assert "content-length" not in response.headers or int(response.headers["content-length"]) == len(response.body)
        assert rewrite.call_args.args[0] == html
        assert len(metadata_threads) == 2
        assert request_thread not in metadata_threads
        response = await dsh_web._proxy_http(request("/assets/app.js"), "assets/app.js", SimpleNamespace(id="owner"))
        assert response.headers["content-encoding"] == "gzip"
        assert b"".join([chunk async for chunk in response.body_iterator]) == asset
        assert session.auto_decompress is False


def test_readonly_html_maps_vite_dot_relative_assets_to_shared_static_route():
    html = '''<html><head>
      <script type="module" crossorigin src="./assets/index-Td6ENb4J.js"></script>
      <link rel="modulepreload" crossorigin href="./assets/vendor-iXs7Ea4c.js">
      <link rel="stylesheet" crossorigin href="./assets/vendor-BNsW4eBh.css">
      <link rel="stylesheet" crossorigin href="assets/index-iXtFbp0B.css">
      <script>const bundles={"client":"./plugins/@deepseek-ai/dsh-client-modules/client.js"}</script>
      <link rel="icon" href="/favicon.svg">
      </head><body><a href="/api/session/history">History</a><img src="//external.example/logo.svg"></body></html>'''
    surface = "/api/v1/chats/owned/preview/dsh"
    result = dsh_web.rewrite_dsh_html(html, surface, static_base_path=dsh_web.DSH_STATIC_BASE_PATH,
        session_id="native", embedded=True, read_only=True)
    for asset in ("index-Td6ENb4J.js", "vendor-iXs7Ea4c.js", "vendor-BNsW4eBh.css", "index-iXtFbp0B.css"):
        assert f'"{dsh_web.DSH_STATIC_BASE_PATH}/assets/{asset}"' in result
    assert f'"{dsh_web.DSH_STATIC_BASE_PATH}/plugins/@deepseek-ai/dsh-client-modules/client.js"' in result
    assert f'"{surface}/api/session/history"' in result
    assert '"//external.example/logo.svg"' in result
    assert "window.__DSH_READ_ONLY__ = true" in result
    assert "./assets/" not in result and f"{surface}/assets/" not in result


def _event_result_request(args, *, native=True):
    envelope = {"type": "client-request", "rpcId": "answer", "method": "$events/result",
        "payload": {"args": args} if native else args}
    body = json.dumps(envelope).encode()
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}
    request = Request({"type": "http", "method": "POST", "path": "/api/$events/result",
        "headers": [(b"content-type", b"application/json")], "scheme": "http",
        "server": ("test", 80), "query_string": b""}, receive)
    return request, envelope


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [
    {"kind": "next"},
    {"kind": "result", "value": {"accepted": True}},
    {"kind": "rejected", "error": {"name": "Error", "message": "Listener failed"}},
])
async def test_native_event_result_keeps_named_arguments_and_owned_correlation(monkeypatch, outcome):
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from open_webui.utils.dsh_scope_wire import ScopedStreams

    forwarded = []
    async def answer(request):
        forwarded.append(await request.json())
        return web.json_response({"result": {"ok": True}})
    app = web.Application()
    app.router.add_post("/api/$events/result", answer)
    async with TestServer(app) as server, dsh_web._new_proxy_session() as client:
        monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=client))
        target = dsh_web.DshProxyTarget(base_url=str(server.make_url("/")).rstrip("/"),
            headers={}, connection={}, policy_id="test", context_id="test", direct=False)
        monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(return_value=target))
        context = SimpleNamespace(chat_id="chat", terminal_context_id="chat", harness_session_id="mine", session={})
        streams = ScopedStreams(lambda identity: identity == "mine", "/workspace")
        assert streams.admit({"type": "open", "streamId": "events", "endpoint": "$events", "payload": {"args": {}}})
        assert streams.admit({"type": "open", "streamId": "history", "endpoint": "session/follow", "payload": {"args": {
            "request": {"address": {"kind": "session", "sessionId": "mine"}},
        }}})
        frames = [
            {"type": "item", "streamId": "events", "value": {"type": "ready", "clientId": "reader"}},
            {"type": "item", "streamId": "events", "value": {"type": "waterfall",
                "event": "approval/request", "agentId": "mine", "eventId": "decision"}},
        ]
        async def incoming():
            for frame in frames:
                yield SimpleNamespace(type=dsh_web.aiohttp.WSMsgType.TEXT, data=json.dumps(frame))
        owners = {}
        monkeypatch.setattr(dsh_web, "_dsh_event_results", owners)
        socket = SimpleNamespace(send_text=AsyncMock(), close=AsyncMock())
        await dsh_web._upstream_to_client(socket, incoming(), streams=streams, context=context,
            user_id="owner", target=target)
        assert owners == {("owner", "chat", "reader", "decision"): streams}
        request, envelope = _event_result_request({"clientId": "reader", "eventId": "decision", "outcome": outcome})
        response = await dsh_web._proxy_http(request, "api/$events/result", SimpleNamespace(id="owner"), context=context)
        assert response.status_code == 200
        assert json.loads(b"".join([chunk async for chunk in response.body_iterator])) == {"result": {"ok": True}}
        await response.background()
        assert forwarded == [envelope]
        assert owners == {}
        assert streams.pending == {}
        assert streams.pending_streams == {}
        assert streams.streams == {"events": "$events", "history": "session/follow"}
        socket.close.assert_not_awaited()
        replay, _ = _event_result_request(envelope["payload"]["args"])
        with pytest.raises(HTTPException) as rejected:
            await dsh_web._proxy_http(replay, "api/$events/result", SimpleNamespace(id="owner"), context=context)
        assert rejected.value.status_code == 403
        assert forwarded == [envelope]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["other-user", "other-chat", "other-client", "expired", "closed-stream", "flat-payload"])
async def test_native_event_result_rejects_foreign_or_retired_correlation(monkeypatch, failure):
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from open_webui.utils.dsh_scope_wire import ScopedStreams

    streams = ScopedStreams(lambda identity: identity == "mine", "/workspace")
    assert streams.admit({"type": "open", "streamId": "events", "endpoint": "$events", "payload": {"args": {}}})
    streams.filter({"type": "item", "streamId": "events", "value": {"type": "ready", "clientId": "reader"}})
    streams.filter({"type": "item", "streamId": "events", "value": {"type": "waterfall",
        "event": "approval/request", "agentId": "mine", "eventId": "decision"}})
    owners = {("owner", "chat", "reader", "decision"): streams}
    if failure == "expired":
        streams.filter({"type": "item", "streamId": "events", "value": {"type": "cancel", "eventId": "decision"}})
    elif failure == "closed-stream":
        streams.close_stream("events")
    monkeypatch.setattr(dsh_web, "_dsh_event_results", owners)
    get_client = AsyncMock()
    monkeypatch.setattr(dsh_web, "_get_proxy_session", get_client)
    context = SimpleNamespace(chat_id="other" if failure == "other-chat" else "chat")
    user = SimpleNamespace(id="other" if failure == "other-user" else "owner")
    request, _ = _event_result_request({"clientId": "other" if failure == "other-client" else "reader",
        "eventId": "decision", "outcome": {"kind": "next"}}, native=failure != "flat-payload")
    with pytest.raises(HTTPException) as rejected:
        await dsh_web._proxy_http(request, "api/$events/result", user, context=context)
    assert rejected.value.status_code == 403
    get_client.assert_not_awaited()
    if failure in {"other-user", "other-chat", "other-client", "flat-payload"}:
        assert owners == {("owner", "chat", "reader", "decision"): streams}
        assert streams.pending == {"decision": "mine"}


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["allowed-once", {"answers": {"question": "Synthetic answer"}}])
async def test_run_interaction_response_sends_native_named_arguments(monkeypatch, value):
    from unittest.mock import AsyncMock
    from open_webui.utils import harness_runtime

    forwarded = []
    async def answer(request):
        envelope = await request.json()
        forwarded.append(envelope)
        if envelope["payload"] != {"args": {"clientId": "reader", "eventId": "decision",
            "outcome": {"kind": "result", "value": value}}}:
            return web.json_response({"rpcId": envelope["rpcId"], "result": {"ok": False,
                "error": {"code": "gateway/arguments-invalid", "message": "Expected named args"}}})
        return web.json_response({"rpcId": envelope["rpcId"], "result": {"ok": True}})
    app = web.Application()
    app.router.add_post("/agent/api/$events/result", answer)
    async with TestServer(app) as server, dsh_web._new_proxy_session() as session:
        monkeypatch.setattr(harness_runtime, "_get_harness_http_session", AsyncMock(return_value=session))
        async with harness_runtime.HarnessClient(str(server.make_url("/")).rstrip("/"), {}) as client:
            assert await client.respond("reader:decision", value) == {"accepted": True}
        assert len(forwarded) == 1
        assert forwarded[0]["method"] == "$events/result"
        assert forwarded[0]["payload"]["args"]["outcome"] == {"kind": "result", "value": value}
