import asyncio
import json
import pytest

from fastapi import HTTPException

from terminals.config import settings
from terminals.routers import auth, proxy


@pytest.mark.parametrize("user_id", ["user-a", ""])
def test_admin_api_rejects_user_scoped_service_key(monkeypatch, user_id):
    monkeypatch.setattr(settings, "api_key", "service-secret")
    with pytest.raises(HTTPException) as error:
        asyncio.run(auth.verify_admin_api_key("Bearer service-secret", user_id))
    assert error.value.status_code == 403


def test_admin_api_accepts_control_plane_service_key(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "service-secret")
    asyncio.run(auth.verify_admin_api_key("Bearer service-secret", None))


class FakeWebSocket:
    def __init__(self, payload: dict):
        self.payload = payload
        self.accepted = False
        self.closed = None

    async def accept(self):
        self.accepted = True

    async def receive_text(self):
        return json.dumps(self.payload)

    async def close(self, code: int, reason: str):
        self.closed = (code, reason)


def test_http_auth_accepts_static_key_with_openwebui_enabled(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "service-secret")
    monkeypatch.setattr(settings, "open_webui_url", "http://webui:8080")

    verified = asyncio.run(auth.verify_api_key("Bearer service-secret"))

    assert verified is None


def test_http_auth_falls_through_to_user_jwt(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "service-secret")
    monkeypatch.setattr(settings, "open_webui_url", "http://webui:8080")

    async def validate(token: str):
        assert token == "user-jwt"
        return "user-a"

    monkeypatch.setattr(auth, "validate_token", validate)

    assert asyncio.run(auth.verify_api_key("Bearer user-jwt")) == "user-a"


def test_websocket_auth_accepts_static_key_with_openwebui_enabled(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "service-secret")
    monkeypatch.setattr(settings, "open_webui_url", "http://webui:8080")
    ws = FakeWebSocket({"type": "auth", "token": "service-secret"})

    verified = asyncio.run(proxy._validate_ws_auth(ws, "workspace-a"))

    assert verified == "workspace-a"
    assert ws.accepted is True
    assert ws.closed is None


def test_websocket_jwt_cannot_claim_another_user(monkeypatch):
    async def verify(_authorization: str):
        return "user-a"

    monkeypatch.setattr(proxy, "verify_api_key", verify)
    ws = FakeWebSocket({"type": "auth", "token": "user-jwt"})

    verified = asyncio.run(proxy._validate_ws_auth(ws, "user-b"))

    assert verified is None
    assert ws.closed == (4003, "user_id does not match authenticated identity")


def test_websocket_rejects_invalid_bearer(monkeypatch):
    async def verify(_authorization: str):
        raise HTTPException(status_code=401, detail="Invalid token")

    monkeypatch.setattr(proxy, "verify_api_key", verify)
    ws = FakeWebSocket({"type": "auth", "token": "invalid"})

    verified = asyncio.run(proxy._validate_ws_auth(ws, "user-a"))

    assert verified is None
    assert ws.closed == (4001, "Invalid token")
