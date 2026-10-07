import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from wangh.runtime import gateway


@pytest.fixture
def session_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    gateway._read_harness_cookie.cache_clear()
    return tmp_path / "gateway-auth.json"


def publish(path, cookie):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps({"cookie": cookie}))
    pending.replace(path)


def test_gateway_reloads_rotated_cookie_without_parsing_every_request(session_file):
    publish(session_file, "dsh-auth-worker=first.signature")
    assert gateway._harness_auth_headers()["cookie"] == "dsh-auth-worker=first.signature"
    assert gateway._harness_auth_headers()["cookie"] == "dsh-auth-worker=first.signature"
    assert gateway._read_harness_cookie.cache_info().hits == 1
    publish(session_file, "dsh-auth-worker=second.signature")
    assert gateway._harness_auth_headers()["cookie"] == "dsh-auth-worker=second.signature"


@pytest.mark.parametrize("value", [None, "not-json", '{"cookie":"session=wrong"}', '{"cookie":"dsh-auth-x=bad\\r\\nheader"}'])
def test_gateway_waits_for_valid_private_session(session_file, value):
    if value is not None:
        session_file.write_text(value)
    with pytest.raises(HTTPException) as failure:
        gateway._harness_auth_headers()
    assert failure.value.status_code == 503


def test_internal_session_replaces_inbound_secrets_for_http_and_websocket(session_file):
    publish(session_file, "dsh-auth-worker=private.signature")
    inbound = [
        (b"host", b"public.example"),
        (b"origin", b"https://public.example"),
        (b"cookie", b"token=user-cookie; dsh-auth-worker=forged"),
        (b"authorization", b"Bearer gateway-key"),
    ]
    request = Request({"type": "http", "headers": inbound})
    headers = gateway._request_headers(request, True)
    assert headers == {
        "host": "127.0.0.1:8765", "origin": gateway.HARNESS_ORIGIN,
        "cookie": "dsh-auth-worker=private.signature",
    }
    websocket = SimpleNamespace(scope={"headers": inbound}, headers=request.headers)
    assert gateway._websocket_headers(websocket, True) == {"cookie": "dsh-auth-worker=private.signature"}
    # The separate Executor/OpenTerminal path retains its own authentication.
    assert gateway._request_headers(request, False)["authorization"] == "Bearer gateway-key"
