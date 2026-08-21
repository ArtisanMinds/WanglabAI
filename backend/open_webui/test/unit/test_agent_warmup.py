import asyncio
import os
from decimal import Decimal
from types import SimpleNamespace

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils import agent_warmup


def test_auth_warmup_deduplicates_concurrent_requests(monkeypatch):
    calls = []
    user = SimpleNamespace(id="user-1")
    request = SimpleNamespace()

    async def fake_warm(_request, _user):
        calls.append((_request, _user))
        await asyncio.sleep(0)

    monkeypatch.setattr(agent_warmup, "AGENT_RUNTIME_PREWARM_ON_AUTH", True)
    monkeypatch.setattr(agent_warmup, "_warm", fake_warm)
    agent_warmup._inflight.clear()
    agent_warmup._successful_until.clear()

    async def exercise():
        await asyncio.gather(
            agent_warmup.schedule_agent_runtime_warmup(request, user),
            agent_warmup.schedule_agent_runtime_warmup(request, user),
        )

    asyncio.run(exercise())

    assert calls == [(request, user)]
    assert "user-1" not in agent_warmup._inflight


def test_auth_warmup_is_best_effort_when_disabled(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_warmup, "AGENT_RUNTIME_PREWARM_ON_AUTH", False)

    async def fake_warm(*_args):
        calls.append(True)

    monkeypatch.setattr(agent_warmup, "_warm", fake_warm)
    agent_warmup._inflight.clear()
    agent_warmup._successful_until.clear()

    asyncio.run(
        agent_warmup.schedule_agent_runtime_warmup(
            SimpleNamespace(), SimpleNamespace(id="user-2")
        )
    )

    assert calls == []


def test_auth_start_registers_without_waiting_for_runtime(monkeypatch):
    user = SimpleNamespace(id="user-nonblocking")
    request = SimpleNamespace()
    agent_warmup._inflight.clear()
    agent_warmup._successful_until.clear()

    async def exercise():
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake_warm(_request, _user):
            started.set()
            await release.wait()
            return True

        monkeypatch.setattr(agent_warmup, "_warm", fake_warm)
        monkeypatch.setattr(agent_warmup, "AGENT_RUNTIME_PREWARM_ON_AUTH", True)
        await agent_warmup.start_agent_runtime_warmup(request, user)
        task = agent_warmup._inflight["user-nonblocking"]
        await started.wait()
        assert not task.done()
        release.set()
        assert await task is True

    asyncio.run(exercise())
    assert "user-nonblocking" not in agent_warmup._inflight


def test_first_chat_waiter_shares_auth_warmup_task(monkeypatch):
    calls = []
    started = asyncio.Event()
    release = asyncio.Event()
    user = SimpleNamespace(id="user-shared")
    request = SimpleNamespace()

    async def fake_warm(_request, _user):
        calls.append((_request, _user))
        started.set()
        await release.wait()
        return True

    monkeypatch.setattr(agent_warmup, "_warm", fake_warm)
    monkeypatch.setattr(agent_warmup, "AGENT_RUNTIME_PREWARM_ON_AUTH", True)
    agent_warmup._inflight.clear()
    agent_warmup._successful_until.clear()

    async def exercise():
        auth_task = asyncio.create_task(
            agent_warmup.schedule_agent_runtime_warmup(request, user)
        )
        await started.wait()
        chat_waiter = asyncio.create_task(
            agent_warmup.await_agent_runtime_warmup(user)
        )
        await asyncio.sleep(0)
        assert calls == [(request, user)]
        release.set()
        await auth_task
        assert await chat_waiter is True

    asyncio.run(exercise())
    assert "user-shared" not in agent_warmup._inflight


def test_direct_api_without_auth_warmup_uses_normal_route_fallback(monkeypatch):
    calls = []
    user = SimpleNamespace(id="user-chat-first")
    async def fake_warm(_request, _user):
        calls.append((_request, _user))
        return True

    monkeypatch.setattr(agent_warmup, "_warm", fake_warm)
    monkeypatch.setattr(agent_warmup, "AGENT_RUNTIME_PREWARM_ON_AUTH", True)
    agent_warmup._inflight.clear()
    agent_warmup._successful_until.clear()

    assert asyncio.run(agent_warmup.await_agent_runtime_warmup(user)) is True
    assert calls == []


def test_session_user_registers_warmup_before_returning(monkeypatch):
    """The session endpoint must register the task during the request.

    This guards the authentication-time latency optimization from regressing
    into a post-response race with the first chat.
    """

    from open_webui.routers import auths

    user = SimpleNamespace(
        id="user-1",
        email="user@example.test",
        name="Test User",
        role="user",
        profile_image_url="/user.png",
        bio=None,
        gender=None,
        date_of_birth=None,
        status_emoji=None,
        status_message=None,
        status_expires_at=None,
    )
    request = SimpleNamespace(
        headers={"Authorization": "Bearer session-token"},
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(USER_PERMISSIONS={}),
            )
        ),
    )
    response = SimpleNamespace(set_cookie=lambda **_kwargs: None)
    started = []

    async def fake_start(_request, _user):
        started.append((_request, _user))

    monkeypatch.setattr(auths, "decode_token", lambda _token: {"exp": 4_000_000_000})
    monkeypatch.setattr(auths, "get_permissions", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(auths, "start_agent_runtime_warmup", fake_start)
    monkeypatch.setattr(
        auths.Credits,
        "init_credit_by_user_id",
        lambda _user_id: SimpleNamespace(credit=Decimal("1")),
    )

    result = asyncio.run(
        auths.get_session_user(
            request,
            response,
            user,
            None,
        )
    )

    assert result["id"] == "user-1"
    assert started == [(request, user)]
