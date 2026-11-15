import asyncio
import time
from datetime import datetime, timezone

import pytest

from terminals.backends import base as backend_base
from terminals.backends.base import Backend


class FakeBackend(Backend):
    def __init__(self) -> None:
        super().__init__()
        self.provisions = 0
        self.teardowns: list[str] = []
        self.fail_teardown = False

    async def provision(self, user_id, policy_id="default", context_id="default", spec=None):
        self.provisions += 1
        await asyncio.sleep(0)
        return {
            "instance_id": f"executor-{user_id}",
            "instance_name": f"executor-{user_id}",
            "api_key": "test-key",
            "host": "127.0.0.1",
            "port": 8000,
        }

    async def start(self, instance_id):
        return True

    async def teardown(self, instance_id):
        self.teardowns.append(instance_id)
        if self.fail_teardown:
            raise RuntimeError("teardown failed")

    async def status(self, instance_id):
        return "running"

    async def close(self):
        return None

    async def _apply_due_reset(self, user_id, policy_id, context_id, spec):
        return False


@pytest.mark.asyncio
async def test_same_user_concurrent_requests_share_one_executor():
    backend = FakeBackend()

    first, second = await asyncio.gather(
        backend.ensure_terminal("user-a", context_id="default"),
        backend.ensure_terminal("user-a", context_id="default"),
    )

    assert first == second
    assert backend.provisions == 1
    assert list(backend._instances) == [("user-a", "default", "default")]


@pytest.mark.asyncio
async def test_idle_reaper_removes_runtime_but_keeps_failed_teardown_tracked(monkeypatch):
    backend = FakeBackend()
    spec = {"idle_timeout_minutes": 1}
    await backend.ensure_terminal("user-a", spec=spec)
    key = backend._key("user-a")
    backend._activity[key] = time.monotonic() - 61

    async def no_reset(*_args, **_kwargs):
        return False

    async def no_shared_activity(*_args, **_kwargs):
        return None

    monkeypatch.setattr(backend_base, "reset_due_for", no_reset)
    monkeypatch.setattr(backend_base, "terminal_last_active_at", no_shared_activity)

    backend.fail_teardown = True
    await backend._reap_idle()
    assert key in backend._instances

    backend.fail_teardown = False
    await backend._reap_idle()
    assert key not in backend._instances
    assert backend.teardowns == ["executor-user-a", "executor-user-a"]


@pytest.mark.asyncio
@pytest.mark.parametrize("shared_idle_seconds, reaped", [(61, True), (20, False)])
async def test_shared_heartbeat_preserves_elapsed_idle_time(
    monkeypatch, shared_idle_seconds, reaped
):
    backend = FakeBackend()
    await backend.ensure_terminal("user-a", spec={"idle_timeout_minutes": 1})
    key = backend._key("user-a")
    wall_now = time.time()
    backend._activity[key] = time.monotonic() - 120
    backend._activity_wall[key] = wall_now - 120

    async def no_reset(*_args, **_kwargs):
        return False

    async def shared_activity(*_args, **_kwargs):
        return datetime.fromtimestamp(wall_now - shared_idle_seconds, timezone.utc)

    monkeypatch.setattr(backend_base, "reset_due_for", no_reset)
    monkeypatch.setattr(backend_base, "terminal_last_active_at", shared_activity)

    await backend._reap_idle()

    assert (key not in backend._instances) is reaped
    if not reaped:
        assert time.monotonic() - backend._activity[key] == pytest.approx(
            shared_idle_seconds, abs=1
        )
