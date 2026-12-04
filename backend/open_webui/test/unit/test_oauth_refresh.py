import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
from aiohttp import web
import pytest

from open_webui.utils import oauth


def _manager():
    manager = object.__new__(oauth.OAuthManager)
    manager.app = SimpleNamespace(state=SimpleNamespace(redis=None))
    manager._refresh_locks = {}
    return manager


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,secret,include_client_id",
    [
        ("client_secret_basic", "client-secret", False),
        ("client_secret_basic", "client-secret", True),
        ("client_secret_post", "client-secret", False),
        (None, "client-secret", False),
        ("none", None, False),
    ],
)
async def test_refresh_authenticates_with_the_configured_method_and_keeps_the_session(
    monkeypatch, method, secret, include_client_id
):
    """A provider accepting only Basic must not make refresh delete a valid session."""
    received = []
    base_url = ""

    async def discovery(_request):
        return web.json_response({"token_endpoint": f"{base_url}/token"})

    async def token(request):
        form = dict(await request.post())
        authorization = request.headers.get("Authorization")
        received.append((form, authorization))
        if method == "client_secret_basic":
            if authorization != aiohttp.BasicAuth("client-id", secret).encode():
                return web.json_response({"error": "invalid_client"}, status=401)
            if "client_secret" in form or (not include_client_id and "client_id" in form):
                return web.json_response({"error": "duplicate_client_credentials"}, status=400)
        return web.json_response({"access_token": "fresh-access-token", "expires_in": 3600})

    app = web.Application()
    app.router.add_get("/discovery", discovery)
    app.router.add_post("/token", token)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        base_url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        client = SimpleNamespace(
            client_id="client-id",
            client_secret=secret,
            client_kwargs={"token_endpoint_auth_method": method, "scope": "openid profile"},
            _server_metadata_url=f"{base_url}/discovery",
        )
        manager = _manager()
        manager._clients = {"provider": client}
        session = SimpleNamespace(
            id="session-id", provider="provider", expires_at=0,
            token={"access_token": "old-access-token", "refresh_token": "saved-refresh-token"},
        )
        monkeypatch.setattr(oauth, "OAUTH_ACCESS_TOKEN_REQUEST_INCLUDE_CLIENT_ID", include_client_id)
        monkeypatch.setattr(oauth.auth_manager_config, "OAUTH_REFRESH_TOKEN_INCLUDE_SCOPE", True)
        monkeypatch.setattr(oauth.OAuthSessions, "get_session_by_id_and_user_id", Mock(return_value=session))
        monkeypatch.setattr(oauth.OAuthSessions, "get_session_by_id", Mock(return_value=session))
        update = Mock(side_effect=lambda session_id, token: SimpleNamespace(id=session_id, token=token))
        delete = Mock()
        monkeypatch.setattr(oauth.OAuthSessions, "update_session_by_id", update)
        monkeypatch.setattr(oauth.OAuthSessions, "delete_session_by_id", delete)

        before = datetime.now().timestamp()
        refreshed = await manager.get_oauth_token("user-id", session.id, force_refresh=True)

        assert refreshed is not None
        assert refreshed["access_token"] == "fresh-access-token"
        assert refreshed["refresh_token"] == "saved-refresh-token"
        assert refreshed["issued_at"] >= before
        assert refreshed["expires_at"] >= int(before) + 3600
        update.assert_called_once_with(session.id, refreshed)
        delete.assert_not_called()
        assert len(received) == 1
        form, authorization = received[0]
        expected_form = {
            "grant_type": "refresh_token", "refresh_token": "saved-refresh-token",
            "scope": "openid profile",
        }
        if method != "client_secret_basic" or include_client_id:
            expected_form["client_id"] = "client-id"
        if secret and method != "client_secret_basic":
            expected_form["client_secret"] = secret
        assert form == expected_form
        if method != "client_secret_basic":
            assert authorization is None
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["discovery", "token"])
@pytest.mark.parametrize("status", [400, 401, 429, 500, 503])
async def test_refresh_retains_grant_only_for_transient_http_failures(monkeypatch, stage, status):
    base_url = ""

    async def discovery(_request):
        if stage == "discovery":
            return web.json_response({"error": "unavailable"}, status=status)
        return web.json_response({"token_endpoint": f"{base_url}/token"})

    async def token(_request):
        return web.json_response({"error": "unavailable"}, status=status)

    app = web.Application()
    app.router.add_get("/discovery", discovery)
    app.router.add_post("/token", token)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        base_url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        manager = _manager()
        manager._clients = {"provider": SimpleNamespace(
            client_id="client", client_secret=None, client_kwargs={},
            _server_metadata_url=f"{base_url}/discovery",
        )}
        session = SimpleNamespace(id="session", provider="provider", expires_at=0,
                                  token={"refresh_token": "only-saved-grant"})
        monkeypatch.setattr(oauth.OAuthSessions, "get_session_by_id_and_user_id", Mock(return_value=session))
        monkeypatch.setattr(oauth.OAuthSessions, "get_session_by_id", Mock(return_value=session))
        delete, update = Mock(), Mock()
        monkeypatch.setattr(oauth.OAuthSessions, "delete_session_by_id", delete)
        monkeypatch.setattr(oauth.OAuthSessions, "update_session_by_id", update)
        assert await manager.get_oauth_token("user", session.id) is None
        update.assert_not_called()
        if status == 429 or status >= 500:
            delete.assert_not_called()
        else:
            delete.assert_called_once_with(session.id)
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [aiohttp.ClientConnectionError("offline"), TimeoutError()])
async def test_refresh_transport_failure_keeps_session(monkeypatch, failure):
    from unittest.mock import AsyncMock

    manager = _manager()
    session = SimpleNamespace(id="session", provider="provider", expires_at=0)
    monkeypatch.setattr(oauth.OAuthSessions, "get_session_by_id_and_user_id", Mock(return_value=session))
    delete = Mock()
    monkeypatch.setattr(oauth.OAuthSessions, "delete_session_by_id", delete)
    monkeypatch.setattr(manager, "_perform_token_refresh", AsyncMock(side_effect=failure))
    assert await manager.get_oauth_token("user", session.id) is None
    delete.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("distributed", [False, True])
async def test_concurrent_refresh_reuses_one_rotated_token(monkeypatch, distributed):
    shared_lock = asyncio.Lock()
    redis = SimpleNamespace(lock=Mock(return_value=shared_lock)) if distributed else None
    manager = _manager()
    manager.app.state.redis = redis
    # Separate worker managers must coordinate through the same Redis lock.
    second = _manager() if distributed else manager
    second.app.state.redis = redis
    stale = SimpleNamespace(id="session", provider="provider", expires_at=0,
                            token={"refresh_token": "original"})
    stored = stale
    started, release = asyncio.Event(), asyncio.Event()

    async def rotate(session):
        started.set()
        await release.wait()
        assert session.token == {"refresh_token": "original"}
        return {"access_token": "fresh", "refresh_token": "rotated"}

    def save(session_id, token):
        nonlocal stored
        stored = SimpleNamespace(id=session_id, token=token)
        return stored

    monkeypatch.setattr(oauth.OAuthSessions, "get_session_by_id_and_user_id", Mock(return_value=stale))
    monkeypatch.setattr(oauth.OAuthSessions, "get_session_by_id", lambda _: stored)
    monkeypatch.setattr(oauth.OAuthSessions, "update_session_by_id", save)
    delete = Mock()
    monkeypatch.setattr(oauth.OAuthSessions, "delete_session_by_id", delete)
    refresh = AsyncMock(side_effect=rotate)
    manager._perform_token_refresh = refresh
    second._perform_token_refresh = refresh

    first = asyncio.create_task(manager.get_oauth_token("owner", "session"))
    await started.wait()
    other = asyncio.create_task(second.get_oauth_token("owner", "session"))
    release.set()
    assert await asyncio.gather(first, other) == [stored.token, stored.token]
    refresh.assert_awaited_once()
    delete.assert_not_called()
    if distributed:
        assert redis.lock.call_count == 2
        redis.lock.assert_called_with(
            f"{oauth.REDIS_KEY_PREFIX}:oauth:refresh_lock:session", timeout=60
        )
