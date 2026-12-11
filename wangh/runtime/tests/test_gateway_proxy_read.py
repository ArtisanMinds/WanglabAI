import asyncio
import gzip
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from wangh.runtime import gateway


@pytest.mark.parametrize("method, headers, body, expected_calls", [
    ("GET", [], b"", 2),
    ("HEAD", [], b"", 2),
    ("GET", [(b"content-length", b"0")], b"", 2),
    ("GET", [(b"content-length", b"3")], b"abc", 1),
    ("POST", [(b"transfer-encoding", b"chunked")], b"abc", 1),
])
def test_closed_upstream_connection_retries_only_reads(monkeypatch, method, headers, body, expected_calls):
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    monkeypatch.setattr(gateway, "HAS_TERMINAL", True)
    calls = []

    async def transport(request):
        calls.append(request.method)
        assert request.content == body
        if (b"transfer-encoding", b"chunked") in headers:
            assert request.headers["transfer-encoding"] == "chunked"
        else:
            assert "transfer-encoding" not in request.headers
            assert int(request.headers.get("content-length", 0)) == len(body)
        if len(calls) == 1:
            raise httpx.ReadError("idle connection closed")
        return httpx.Response(200, stream=httpx.ByteStream(b"files"))

    async def exercise():
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            request = Request({
                "type": "http", "method": method, "path": "/files/list",
                "query_string": b"directory=notes", "headers": headers,
                "app": SimpleNamespace(state=SimpleNamespace(client=client)),
            }, receive=receive)
            if expected_calls == 2:
                response = await gateway.proxy_http(request, "files/list")
                assert response.status_code == 200
                assert b"".join([chunk async for chunk in response.body_iterator]) == b"files"
                await response.background()
            else:
                with pytest.raises(HTTPException) as error:
                    await gateway.proxy_http(request, "files/list")
                assert error.value.status_code == 502

    asyncio.run(exercise())
    assert len(calls) == expected_calls


@pytest.mark.asyncio
async def test_fork_baseline_uses_current_session_list_arguments(monkeypatch):
    monkeypatch.setattr(gateway, '_harness_auth_headers', lambda: {})

    async def transport(request):
        envelope = json.loads(request.content)
        assert request.url.path == '/api/session/list'
        assert envelope['method'] == 'session/list'
        assert envelope['payload'] == {'args': {'request': {}}}
        return httpx.Response(200, json={
            'rpcId': envelope['rpcId'], 'result': {'ok': True, 'value': {'items': [
                {'sessionId': 'child-a', 'parentSessionId': 'parent'},
                {'sessionId': 'unrelated', 'parentSessionId': 'other'},
                {'sessionId': 'parent'},
            ]}},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        request = SimpleNamespace(headers={}, app=SimpleNamespace(state=SimpleNamespace(client=client)))
        assert await gateway._harness_child_sessions(request, 'parent') == {'child-a'}


@pytest.mark.asyncio
async def test_compressed_prompt_receipt_returns_decoded_body_and_matching_headers(monkeypatch):
    monkeypatch.setattr(gateway, '_harness_auth_headers', lambda: {})
    monkeypatch.setattr(gateway, '_prompt_receipts', {})
    monkeypatch.setattr(gateway, '_persist_prompt_receipt', AsyncMock())
    envelope = {
        'rpcId': 'compressed-prompt', 'method': 'session/prompt',
        'payload': {'args': {'request': {
            'requestId': 'request-a', 'sessionId': 'session-a',
            'mode': 'queue', 'content': [{'type': 'text', 'text': 'hello'}],
        }}},
    }
    body = json.dumps({'rpcId': envelope['rpcId'], 'result': {
        'ok': True, 'value': {'accepted': True},
    }}).encode()
    compressed = gzip.compress(body)

    async def transport(request):
        assert request.url.path == '/api/session/prompt'
        return httpx.Response(200, stream=httpx.ByteStream(compressed), headers={
            'Content-Type': 'application/json', 'Content-Encoding': 'gzip',
            'Content-Length': str(len(compressed)),
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        request = SimpleNamespace(
            headers={}, body=AsyncMock(return_value=json.dumps(envelope).encode()),
            app=SimpleNamespace(state=SimpleNamespace(client=client)),
        )
        response = await gateway._proxy_harness_mutation(request, 'session/prompt')
        assert response.status_code == 200
        assert response.body == body
        assert 'content-encoding' not in response.headers
        assert int(response.headers['content-length']) == len(body)
        assert response.headers['content-type'] == 'application/json'


@pytest.mark.asyncio
async def test_raw_asset_proxy_preserves_compressed_bytes_and_headers(monkeypatch):
    monkeypatch.delenv('OPEN_TERMINAL_API_KEY', raising=False)
    monkeypatch.setattr(gateway, 'HAS_TERMINAL', True)
    compressed = gzip.compress(b'asset-content')

    async def transport(request):
        return httpx.Response(200, stream=httpx.ByteStream(compressed), headers={
            'Content-Encoding': 'gzip', 'Content-Length': str(len(compressed)),
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        async def receive():
            return {'type': 'http.request', 'body': b'', 'more_body': False}

        request = Request({
            'type': 'http', 'method': 'GET', 'path': '/asset.js',
            'query_string': b'', 'headers': [],
            'app': SimpleNamespace(state=SimpleNamespace(client=client)),
        }, receive=receive)
        response = await gateway.proxy_http(request, 'asset.js')
        assert b''.join([chunk async for chunk in response.body_iterator]) == compressed
        assert response.headers['content-encoding'] == 'gzip'
        assert int(response.headers['content-length']) == len(compressed)
        await response.background()
