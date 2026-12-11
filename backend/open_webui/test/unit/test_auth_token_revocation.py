import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import pytest
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError, TimeoutError as RedisTimeoutError

from open_webui.utils import auth


def _request(redis):
    app = FastAPI()
    app.state.redis = redis
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/protected",
            "headers": [
                (b"cookie", b"token=session-token; oauth_id_token=oauth-token; oauth_session_id=oauth-session"),
            ],
            "app": app,
        }
    )


def _current_user(redis, response, *, background_tasks=None):
    return asyncio.run(
        auth.get_current_user(
            _request(redis), response, background_tasks, auth_token=None
        )
    )


@pytest.mark.parametrize("error_type", [RedisConnectionError, RedisTimeoutError])
def test_revocation_store_outage_is_retryable_and_keeps_session_cookies(error_type):
    redis = SimpleNamespace(get=AsyncMock(side_effect=error_type("unavailable")))
    response = Response()
    with (
        patch.object(auth, "decode_token", return_value={"id": "user-1", "jti": "token-1"}),
        patch.object(auth.Users, "get_user_by_id") as lookup,
        pytest.raises(HTTPException) as failed,
    ):
        _current_user(redis, response)

    assert failed.value.status_code == 503
    assert response.headers.getlist("set-cookie") == []
    redis.get.assert_awaited_once()
    lookup.assert_not_called()


def test_revocation_store_recovers_on_the_next_request_without_signing_in():
    redis = SimpleNamespace(get=AsyncMock(side_effect=[RedisTimeoutError("unavailable"), None]))
    user = SimpleNamespace(id="user-1", email="user@example.test", role="user")
    response = Response()
    with (
        patch.object(auth, "decode_token", return_value={"id": "user-1", "jti": "token-1"}),
        patch.object(auth.Users, "get_user_by_id", return_value=user) as lookup,
    ):
        with pytest.raises(HTTPException) as failed:
            _current_user(redis, response)
        assert failed.value.status_code == 503
        assert _current_user(redis, response) is user

    assert response.headers.getlist("set-cookie") == []
    assert redis.get.await_count == 2
    lookup.assert_called_once_with("user-1")


def test_key_policy_timeout_recovers_and_disabled_keys_are_still_forbidden():
    request = _request(None)
    config = Mock(ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS=False)
    type(config).ENABLE_API_KEYS = PropertyMock(side_effect=[RedisTimeoutError(), False, True])
    request.app.state.config = config
    response = Response()
    token = auth.HTTPAuthorizationCredentials(scheme="Bearer", credentials="sk-test")
    user = SimpleNamespace(id="user-1", email="user@example.test", role="admin")
    with (
        patch.object(auth.Users, "get_user_by_api_key", return_value=user),
        patch.object(auth.Users, "update_last_active_by_id") as activity,
    ):
        for expected in (503, 403):
            with pytest.raises(HTTPException) as failed:
                asyncio.run(auth.get_current_user(request, response, None, token))
            assert failed.value.status_code == expected
        assert asyncio.run(auth.get_current_user(request, response, None, token)) is user
    activity.assert_called_once_with(user.id)
    assert response.headers.getlist("set-cookie") == []


def test_revoked_token_still_rejects_and_clears_session_cookies():
    redis = SimpleNamespace(get=AsyncMock(return_value="1"))
    response = Response()
    with (
        patch.object(auth, "decode_token", return_value={"id": "user-1", "jti": "token-1"}),
        patch.object(auth.Users, "get_user_by_id") as lookup,
        pytest.raises(HTTPException) as failed,
    ):
        _current_user(redis, response)

    assert failed.value.status_code == 401
    cookies = response.headers.getlist("set-cookie")
    assert len(cookies) == 3
    assert all("Max-Age=0" in cookie for cookie in cookies)
    lookup.assert_not_called()


def test_healthy_revocation_check_uses_one_read_and_schedules_user_activity():
    redis = SimpleNamespace(get=AsyncMock(return_value=None))
    user = SimpleNamespace(id="user-1", email="user@example.test", role="user")
    response = Response()
    background = BackgroundTasks()
    with (
        patch.object(auth, "decode_token", return_value={"id": "user-1", "jti": "token-1"}),
        patch.object(auth.Users, "get_user_by_id", return_value=user),
    ):
        assert _current_user(redis, response, background_tasks=background) is user

    redis.get.assert_awaited_once()
    assert response.headers.getlist("set-cookie") == []
    assert len(background.tasks) == 1


@pytest.mark.parametrize("error", [RuntimeError("unexpected"), ResponseError("invalid command")])
def test_unexpected_authentication_errors_are_not_reclassified_as_unavailable(error):
    redis = SimpleNamespace(get=AsyncMock(side_effect=error))
    with (
        patch.object(auth, "decode_token", return_value={"id": "user-1", "jti": "token-1"}),
        pytest.raises(type(error)) as failed,
    ):
        _current_user(redis, Response())

    assert failed.value is error


def test_http_auth_dependency_returns_a_service_unavailable_response():
    app = FastAPI()
    app.state.redis = SimpleNamespace(get=AsyncMock(side_effect=RedisTimeoutError("unavailable")))

    @app.get("/protected")
    async def protected(user=Depends(auth.get_current_user)):
        return {"id": user.id}

    with (
        patch.object(auth, "decode_token", return_value={"id": "user-1", "jti": "token-1"}),
        TestClient(app) as client,
    ):
        response = client.get("/protected", headers={"Cookie": "token=session-token"})

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Authentication service is temporarily unavailable. Please try again."
    }
    assert response.headers.get_list("set-cookie") == []


@pytest.mark.parametrize(
    ("seconds_since_active", "refreshed"),
    [(5, False), (auth.LAST_ACTIVE_REFRESH_SECONDS, True)],
)
def test_last_active_refresh_is_throttled_per_user(seconds_since_active, refreshed):
    now = 1_000_000
    redis = SimpleNamespace(get=AsyncMock(return_value=None))
    user = SimpleNamespace(id="user-1", email="user@example.test", role="user",
        last_active_at=now - seconds_since_active)
    tasks = BackgroundTasks()
    with (
        patch.object(auth, "decode_token", return_value={"id": "user-1", "jti": "token-1"}),
        patch.object(auth.Users, "get_user_by_id", return_value=user),
        patch.object(auth.time, "time", return_value=now),
    ):
        assert _current_user(redis, Response(), background_tasks=tasks) is user

    assert [task.func for task in tasks.tasks] == (
        [auth.Users.update_last_active_by_id] if refreshed else []
    )
