"""Selective OpenWebUI 0.8.10 -> 0.13.0 security/reliability backports.

Every case runs against local code only.  Network, Redis and Socket.IO are
replaced with in-process fakes; no provider or paid model is contacted.
"""

import asyncio
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import pytest
from fastapi import HTTPException

from open_webui.utils import rate_limit, validate, webhook


# ---------------------------------------------------------------------------
# d2e62db69: async, per-request Redis and a bounded in-memory fallback
# ---------------------------------------------------------------------------


def test_rate_limiter_uses_supplied_async_redis_and_shares_budget():
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    first_worker = rate_limit.RateLimiter(limit=2, window=60)
    second_worker = rate_limit.RateLimiter(limit=2, window=60)

    async def run():
        results = [
            await first_worker.is_limited(redis, "a@example.com"),
            await second_worker.is_limited(redis, "a@example.com"),
            await first_worker.is_limited(redis, "a@example.com"),
        ]
        return results, await second_worker.remaining(redis, "a@example.com")

    results, remaining = asyncio.run(run())
    assert results == [False, False, True]
    assert remaining == 0


def test_rate_limiter_falls_back_to_memory_when_redis_fails():
    broken = SimpleNamespace(incr=AsyncMock(side_effect=ConnectionError("down")))
    limiter = rate_limit.RateLimiter(limit=1, window=60)

    async def run():
        return [await limiter.is_limited(broken, "k") for _ in range(2)]

    assert asyncio.run(run()) == [False, True]


def test_memory_store_prunes_keys_never_seen_again(monkeypatch):
    clock = {"now": 10_000}
    monkeypatch.setattr(rate_limit.time, "time", lambda: clock["now"])
    limiter = rate_limit.RateLimiter(limit=5, window=120, bucket_size=60)

    for index in range(50):
        assert limiter._is_limited_memory(f"user-{index}@example.com") is False
    assert sum(len(bucket) for bucket in limiter._memory_store.values()) == 50

    clock["now"] += 60 * 4
    limiter._is_limited_memory("fresh@example.com")
    assert list(limiter._memory_store.values()) == [{"fresh@example.com": 1}]


def test_limiters_do_not_share_memory_state():
    first = rate_limit.RateLimiter(limit=1, window=60)
    second = rate_limit.RateLimiter(limit=1, window=60)
    first._is_limited_memory("shared")
    assert second._get_count_memory("shared") == 0


def test_signin_limiter_holds_no_sync_redis_client():
    from open_webui.routers import auths

    assert not hasattr(auths.signin_rate_limiter, "r")
    assert asyncio.iscoroutinefunction(auths.signin_rate_limiter.is_limited)


# ---------------------------------------------------------------------------
# bd8aa3b6a: password change validates the *new* password
# ---------------------------------------------------------------------------


def test_update_password_validates_new_password(monkeypatch):
    from open_webui.models.auths import UpdatePasswordForm
    from open_webui.routers import auths

    monkeypatch.setattr(auths, "WEBUI_AUTH_TRUSTED_EMAIL_HEADER", None)
    monkeypatch.setattr(
        auths.Auths, "authenticate_user", lambda *a, **k: SimpleNamespace(id="u1")
    )
    validated = []

    def fake_validate(password):
        validated.append(password)
        raise Exception("too weak")

    monkeypatch.setattr(auths, "validate_password", fake_validate)
    update = MagicMock()
    monkeypatch.setattr(auths.Auths, "update_user_password_by_id", update)

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            auths.update_password(
                UpdatePasswordForm(password="Old-pass-1", new_password="weak"),
                session_user=SimpleNamespace(email="u@example.com"),
                db=None,
            )
        )

    assert error.value.status_code == 400
    assert validated == ["weak"]
    update.assert_not_called()


# ---------------------------------------------------------------------------
# 02b2a391e / 435efa31c / e7ba8978c: public-address guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/hook",
        "http://localhost:8080/",
        "http://api.localhost/",
        "http://10.0.0.5/",
        "http://172.17.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data",
        "http://100.64.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[fd00::1]/",
        "http://0.0.0.0/",
        "http://127.0.0.1\\@8.8.8.8/",
        "http://8.8.8.8/\nx",
        "file:///etc/passwd",
        "gopher://8.8.8.8/",
        "http:///nohost",
        "http://8.8.8.8:99999/",
        "",
    ],
)
def test_assert_public_http_url_rejects_internal_and_malformed(url):
    with pytest.raises(ValueError):
        asyncio.run(validate.assert_public_http_url(url))


def test_assert_public_http_url_checks_every_resolved_address():
    loop_infos = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", 443)),
    ]

    async def run(infos):
        loop = asyncio.get_running_loop()
        with patch.object(loop, "getaddrinfo", AsyncMock(return_value=infos)):
            await validate.assert_public_http_url("https://hooks.example.com/x")

    with pytest.raises(ValueError):
        asyncio.run(run(loop_infos))
    asyncio.run(run(loop_infos[:1]))


def test_assert_public_http_url_rejects_unresolvable_host():
    async def run():
        loop = asyncio.get_running_loop()
        with patch.object(
            loop, "getaddrinfo", AsyncMock(side_effect=socket.gaierror("nx"))
        ):
            await validate.assert_public_http_url("https://missing.invalid/")

    with pytest.raises(ValueError):
        asyncio.run(run())


def test_assert_public_http_url_accepts_public_literal():
    asyncio.run(validate.assert_public_http_url("https://8.8.8.8/hook"))
    asyncio.run(validate.assert_public_http_url("http://[2001:4860:4860::8888]/"))


class _FakeResponse:
    def __init__(self, *, status=200, headers=None, body=b""):
        self.status = status
        self.ok = 200 <= status < 300
        self.headers = headers or {}
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def text(self):
        return self._body.decode()

    async def read(self):
        return self._body

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status)


class _FakeSession:
    def __init__(self, response, calls):
        self._response = response
        self._calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def post(self, url, **kwargs):
        self._calls.append(("POST", url, kwargs))
        return self._response

    def get(self, url, **kwargs):
        self._calls.append(("GET", url, kwargs))
        return self._response


def _patch_session(monkeypatch, module, response):
    calls = []
    monkeypatch.setattr(
        module.aiohttp,
        "ClientSession",
        lambda *a, **k: _FakeSession(response, calls),
    )
    return calls


def test_user_webhook_to_internal_address_is_not_sent(monkeypatch):
    calls = _patch_session(monkeypatch, webhook, _FakeResponse())
    sent = asyncio.run(
        webhook.post_webhook("WangH", "http://redis:6379/", "m", {"action": "chat"})
    )
    assert sent is False
    assert calls == []


def test_user_webhook_to_public_address_disables_redirects(monkeypatch):
    calls = _patch_session(monkeypatch, webhook, _FakeResponse())
    sent = asyncio.run(
        webhook.post_webhook("WangH", "https://8.8.8.8/hook", "m", {"action": "chat"})
    )
    assert sent is True
    assert calls[0][1] == "https://8.8.8.8/hook"
    assert calls[0][2]["allow_redirects"] is False


def test_admin_webhook_may_target_internal_service(monkeypatch):
    calls = _patch_session(monkeypatch, webhook, _FakeResponse())
    sent = asyncio.run(
        webhook.post_webhook(
            "WangH",
            "http://notify.internal:8080/hook",
            "m",
            {"action": "signup"},
            allow_private=True,
        )
    )
    assert sent is True
    assert calls[0][2]["allow_redirects"] is True


# ---------------------------------------------------------------------------
# OAuth profile picture: SSRF guard, no redirects, raster MIME allow-list
# ---------------------------------------------------------------------------


def _picture(monkeypatch, url, response):
    from open_webui.utils import oauth

    calls = _patch_session(monkeypatch, oauth, response)
    manager = oauth.OAuthManager.__new__(oauth.OAuthManager)
    return asyncio.run(manager._process_picture_url(url, "tok")), calls


def test_oauth_picture_rejects_internal_url(monkeypatch):
    result, calls = _picture(
        monkeypatch, "http://169.254.169.254/latest", _FakeResponse(body=b"x")
    )
    assert result == "/user.png"
    assert calls == []


def test_oauth_picture_rejects_svg_and_disables_redirects(monkeypatch):
    result, calls = _picture(
        monkeypatch,
        "https://8.8.8.8/avatar.png",
        _FakeResponse(headers={"Content-Type": "image/svg+xml"}, body=b"<svg/>"),
    )
    assert result == "/user.png"
    assert calls[0][2]["allow_redirects"] is False


def test_oauth_picture_keeps_png(monkeypatch):
    result, _ = _picture(
        monkeypatch,
        "https://8.8.8.8/avatar",
        _FakeResponse(headers={"Content-Type": "image/png; q=1"}, body=b"\x89PNG"),
    )
    assert result == "data:image/png;base64,iVBORw=="
    validate.validate_profile_image_url(result)


# ---------------------------------------------------------------------------
# 386ac9581 / 977d638af: Socket.IO session ownership
# ---------------------------------------------------------------------------


def test_event_caller_refuses_another_users_session(monkeypatch):
    from open_webui.socket import main

    monkeypatch.setitem(main.SESSION_POOL, "sid-victim", {"id": "victim"})
    call = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(main.sio, "call", call)
    caller = main.get_event_call(
        {"session_id": "sid-victim", "chat_id": "c", "message_id": "m", "user_id": "attacker"}
    )
    assert asyncio.run(caller({"type": "execute:python"})) == {
        "error": "Client session disconnected."
    }
    call.assert_not_called()


def test_event_caller_reaches_own_session(monkeypatch):
    from open_webui.socket import main

    monkeypatch.setitem(main.SESSION_POOL, "sid-own", {"id": "owner"})
    call = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(main.sio, "call", call)
    caller = main.get_event_call(
        {"session_id": "sid-own", "chat_id": "c", "message_id": "m", "user_id": "owner"}
    )
    assert asyncio.run(caller({"type": "input"})) == {"ok": True}
    assert call.await_args.kwargs["to"] == "sid-own"


def test_disconnect_user_sessions_drops_every_socket(monkeypatch):
    from open_webui.socket import main

    monkeypatch.setattr(
        main, "get_session_ids_from_room", lambda room: ["s1", "s2"] if room == "user:u1" else []
    )
    disconnect = AsyncMock()
    monkeypatch.setattr(main.sio, "disconnect", disconnect)
    asyncio.run(main.disconnect_user_sessions("u1"))
    assert [c.args[0] for c in disconnect.await_args_list] == ["s1", "s2"]


def test_disconnect_user_sessions_never_raises(monkeypatch):
    from open_webui.socket import main

    def boom(room):
        raise RuntimeError("redis down")

    monkeypatch.setattr(main, "get_session_ids_from_room", boom)
    asyncio.run(main.disconnect_user_sessions("u1"))


# ---------------------------------------------------------------------------
# 7778d7036 / 71d6212ab: Redis reconnect-once retry, async Sentinel sleep
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("async_mode", [True, False])
def test_redis_url_clients_retry_connection_errors_once(monkeypatch, async_mode):
    import redis as redis_sync

    from open_webui.utils import redis as redis_utils

    monkeypatch.setattr(redis_utils, "_CONNECTION_CACHE", {})
    client = redis_utils.get_redis_connection(
        "redis://127.0.0.1:6390/0", [], async_mode=async_mode
    )
    connection = client.connection_pool.make_connection()
    assert connection.retry.get_retries() == 1
    assert connection.retry._supported_errors == (redis_sync.exceptions.ConnectionError,)


def test_async_sentinel_iterator_does_not_block_event_loop():
    import inspect

    from open_webui.utils import redis as redis_utils

    source = inspect.getsource(redis_utils.SentinelRedisProxy.__getattr__)
    async_part = source.split("else:\n\n            def _wrapped", 1)[0]
    assert "time.sleep" not in async_part
    assert async_part.count("await asyncio.sleep") == 2


# ---------------------------------------------------------------------------
# 69b3ec351: SCIM bearer token compared in constant time
# ---------------------------------------------------------------------------


def _scim_request(token):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        ENABLE_SCIM=True, SCIM_TOKEN=SimpleNamespace(value=token)
    )))


def test_scim_token_compare_is_constant_time_and_correct(monkeypatch):
    import hmac

    from open_webui.routers import scim

    seen = []
    real = hmac.compare_digest
    monkeypatch.setattr(scim.hmac, "compare_digest", lambda a, b: seen.append((a, b)) or real(a, b))

    assert scim.get_scim_auth(_scim_request("s3cret"), "Bearer s3cret") is True
    for bad in ("Bearer s3cre", "Bearer s3cret-x", "Bearer 令牌"):
        with pytest.raises(HTTPException) as error:
            scim.get_scim_auth(_scim_request("s3cret"), bad)
        assert error.value.status_code == 401
    assert len(seen) == 4


def test_deleting_user_disconnects_their_sockets(monkeypatch):
    from open_webui.routers import users
    from open_webui.socket import main

    monkeypatch.setattr(users.Users, "get_first_user", lambda db=None: SimpleNamespace(id="root"))
    monkeypatch.setattr(users.Auths, "delete_auth_by_id", lambda user_id: True)
    disconnect = AsyncMock()
    monkeypatch.setattr(main, "disconnect_user_sessions", disconnect)

    assert asyncio.run(
        users.delete_user_by_id("u1", request=None, user=SimpleNamespace(id="admin"), db=None)
    ) is True
    disconnect.assert_awaited_once_with("u1")


# ---------------------------------------------------------------------------
# fc9ad7516: ENABLE_ADMIN_CHAT_ACCESS=False also covers direct chat APIs
# ---------------------------------------------------------------------------


class _GuardPassed(Exception):
    pass


def _chats_router(monkeypatch, *, admin_access):
    from open_webui.routers import chats

    monkeypatch.setattr(chats, "ENABLE_ADMIN_CHAT_ACCESS", admin_access)

    def passed(*args, **kwargs):
        raise _GuardPassed()

    monkeypatch.setattr(chats, "_reject_legacy_dsh_operation", passed)
    monkeypatch.setattr(
        chats.Chats, "get_chat_by_id", lambda id, db=None: SimpleNamespace(id=id, user_id="victim")
    )
    return chats


@pytest.mark.parametrize("endpoint", ["update_chat_message_by_id", "send_chat_message_event_by_id"])
def test_admin_cannot_touch_other_users_messages_without_admin_chat_access(monkeypatch, endpoint):
    chats = _chats_router(monkeypatch, admin_access=False)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            getattr(chats, endpoint)(
                "c1", "m1", MagicMock(), user=SimpleNamespace(id="admin", role="admin"), db=None
            )
        )
    assert error.value.status_code == 401


@pytest.mark.parametrize("endpoint", ["update_chat_message_by_id", "send_chat_message_event_by_id"])
@pytest.mark.parametrize(
    "user,admin_access",
    [
        (SimpleNamespace(id="victim", role="user"), False),  # owner path unchanged
        (SimpleNamespace(id="victim", role="admin"), False),  # admin's own chat
        (SimpleNamespace(id="admin", role="admin"), True),  # explicit admin access
    ],
)
def test_message_routes_keep_owner_and_enabled_admin_paths(monkeypatch, endpoint, user, admin_access):
    chats = _chats_router(monkeypatch, admin_access=admin_access)
    with pytest.raises(_GuardPassed):
        asyncio.run(getattr(chats, endpoint)("c1", "m1", MagicMock(), user=user, db=None))


def _delete_db():
    db = MagicMock()
    db.query.return_value.filter_by.return_value.first.return_value = None
    return db


def test_admin_delete_without_admin_chat_access_is_owner_scoped(monkeypatch):
    chats = _chats_router(monkeypatch, admin_access=False)
    monkeypatch.setattr(chats, "has_permission", lambda *a, **k: True)
    db = _delete_db()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(USER_PERMISSIONS={}))))
    with pytest.raises(HTTPException) as error:
        chats.delete_chat_by_id(request, "c1", user=SimpleNamespace(id="admin", role="admin"), db=db)
    assert error.value.status_code == 404
    assert db.query.return_value.filter_by.call_args.kwargs == {"id": "c1", "user_id": "admin"}


def test_admin_delete_with_admin_chat_access_reaches_any_chat(monkeypatch):
    chats = _chats_router(monkeypatch, admin_access=True)
    db = _delete_db()
    with pytest.raises(HTTPException) as error:
        chats.delete_chat_by_id(None, "c1", user=SimpleNamespace(id="admin", role="admin"), db=db)
    assert error.value.status_code == 404
    assert db.query.return_value.filter_by.call_args.kwargs == {"id": "c1"}


@pytest.mark.parametrize("admin_access,expect_id_lookup", [(False, False), (True, True)])
def test_clone_shared_by_chat_id_requires_admin_chat_access(monkeypatch, admin_access, expect_id_lookup):
    chats = _chats_router(monkeypatch, admin_access=admin_access)
    by_id = MagicMock(return_value=None)
    monkeypatch.setattr(chats.Chats, "get_chat_by_id", by_id)
    monkeypatch.setattr(chats.Chats, "get_chat_by_share_id", lambda id, db=None: None)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            chats.clone_shared_chat_by_id("victim-chat-id", user=SimpleNamespace(id="admin", role="admin"), db=None)
        )
    assert error.value.status_code == 401
    assert by_id.called is expect_id_lookup


def test_clone_shared_by_share_id_still_works_for_everyone(monkeypatch):
    chats = _chats_router(monkeypatch, admin_access=False)
    shared = SimpleNamespace(id="s1", user_id="shared-c1")
    monkeypatch.setattr(chats.Chats, "get_chat_by_share_id", lambda id, db=None: shared)
    by_id = MagicMock()
    monkeypatch.setattr(chats.Chats, "get_chat_by_id", by_id)
    for role in ("user", "admin"):
        with pytest.raises(_GuardPassed):
            asyncio.run(chats.clone_shared_chat_by_id("s1", user=SimpleNamespace(id="u", role=role), db=None))
    by_id.assert_not_called()


# ---------------------------------------------------------------------------
# ENABLE_USER_WEBHOOKS is enforced where user webhooks are sent
# ---------------------------------------------------------------------------


def test_both_user_webhook_send_sites_check_enable_user_webhooks():
    import inspect

    from open_webui.utils import middleware

    source = inspect.getsource(middleware)
    sites = source.split("webhook_url = Users.get_user_webhook_url_by_id(user.id)")
    assert len(sites) == 3
    for before in sites[:2]:
        guard = before[before.rindex("if (") :]
        assert "request.app.state.config.ENABLE_USER_WEBHOOKS" in guard
        assert "not Users.is_user_active(user.id)" in guard


# ---------------------------------------------------------------------------
# ydoc collaborative documents are refused (no WangH consumer, no authz)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "handler,payload",
    [
        ("ydoc_document_join", {"document_id": "note:x", "user_color": "#000"}),
        ("yjs_document_state", {"document_id": "note:x"}),
        ("yjs_document_update", {"document_id": "note:x", "update": [1, 2, 3]}),
        ("yjs_awareness_update", {"document_id": "note:x", "update": [1]}),
    ],
)
def test_ydoc_events_are_rejected(monkeypatch, handler, payload):
    from open_webui.socket import main

    monkeypatch.setitem(main.SESSION_POOL, "sid-1", {"id": "u1", "name": "U"})
    manager = MagicMock()
    for name in ("add_user", "append_to_updates", "get_updates", "document_exists"):
        setattr(manager, name, AsyncMock())
    monkeypatch.setattr(main, "YDOC_MANAGER", manager)
    enter, emit = AsyncMock(), AsyncMock()
    monkeypatch.setattr(main.sio, "enter_room", enter)
    monkeypatch.setattr(main.sio, "emit", emit)
    monkeypatch.setattr(main.sio, "rooms", lambda sid: ["doc_note:x"])
    monkeypatch.setattr(main, "get_session_ids_from_room", lambda room: ["sid-1"])

    assert asyncio.run(getattr(main, handler)("sid-1", payload)) is None
    enter.assert_not_called()
    emit.assert_not_called()
    manager.add_user.assert_not_called()
    manager.append_to_updates.assert_not_called()
    manager.get_updates.assert_not_called()
