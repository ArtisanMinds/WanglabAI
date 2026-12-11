"""OpenWebUI owns one idle lifetime and one provisioning path for a user's runtime."""

import asyncio
import json
import os
import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui import env
from open_webui.utils import agent_terminal

_ROOT = Path(__file__).resolve().parents[4]
USER = "user-a"
CONNECTION = {"url": "http://terminals.test", "key": "admin", "config": {"agent_policy_id": "wanglabai"}}


@pytest.mark.parametrize(
    ("raw", "minutes"),
    [(None, 15), ("", 15), ("abc", 15), ("0", 0), ("-1", 0), ("1", 5), ("10", 10), ("11", 15), ("16", 20), ("99999", 1440)],
)
def test_idle_timeout_is_rounded_up_to_five_minutes(raw, minutes):
    assert env.agent_idle_timeout_minutes(raw) == minutes


def test_dsh_preset_applies_the_same_rounding_and_variable():
    patch = (_ROOT / "wangh/runtime/wanglab.patch.yml").read_text()
    line = next(item for item in patch.splitlines() if "liveAgentIdleTimeoutMinutes" in item)
    assert "AGENT_IDLE_TIMEOUT_MINUTES" in line and "Math.ceil(value / 5) * 5" in line
    assert ": 15" in line  # the same DSH session default


@pytest.mark.parametrize(
    ("raw", "session", "minutes"),
    [(None, 15, 30), ("31", 15, 35), ("10", 15, 15), ("10", 20, 20), ("0", 15, 0), ("30", 0, 0)],
)
def test_executor_idle_is_rounded_and_never_shorter_than_the_dsh_session(raw, session, minutes):
    assert env.agent_terminal_idle_timeout_minutes(raw, session) == minutes


def test_compose_passes_both_openwebui_owned_lifetimes():
    services = json.loads((_ROOT / "wangh/deploy/production/compose.json").read_text())["services"]
    for name in ("webui", "dsh-worker-1", "dsh-worker-2", "dsh-worker-3", "dsh-worker-4"):
        assert services[name]["environment"]["AGENT_IDLE_TIMEOUT_MINUTES"] == "${WANGLAB_AGENT_IDLE_TIMEOUT_MINUTES:-15}"
    assert services["webui"]["environment"]["AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES"] == "${WANGLAB_TERMINALS_IDLE_TIMEOUT_MINUTES:-30}"
    entrypoint = (_ROOT / "wangh/runtime/unified-entrypoint.sh").read_text()
    assert entrypoint.count("${AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES:-30}") == 2


class FakeResponse:
    def __init__(self, status, payload):
        self.status, self.payload = status, payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def json(self, content_type=None):
        return self.payload


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs["json"]))
        return FakeResponse(*self.responses.pop(0))


@pytest.fixture
def terminals(monkeypatch):
    agent_terminal._activity_touched_at.clear()
    agent_terminal._route_cache.clear()

    def install(*responses):
        session = FakeSession(*responses)
        monkeypatch.setattr(agent_terminal, "_get_terminal_http_session", AsyncMock(return_value=session))
        return session

    yield install
    agent_terminal._activity_touched_at.clear()
    agent_terminal._route_cache.clear()


def touch(**kwargs):
    return asyncio.run(agent_terminal.touch_agent_runtime_activity(
        CONNECTION, user_id=USER, policy_id="wanglabai", **kwargs
    ))


def test_activity_reports_are_throttled_and_never_provision(terminals):
    session = terminals((200, {"tracked": True}), (200, {"tracked": True}))
    assert touch() and touch()
    assert len(session.calls) == 1
    url, body = session.calls[0]
    assert url == "http://terminals.test/api/v1/agent-runtime/activity"
    assert re.fullmatch(r"[0-9a-f]{64}", body["user_id"]) and body["policy_id"] == "wanglabai"
    assert touch(force=True)  # run completion is always reported
    assert len(session.calls) == 2


def test_untracked_executor_drops_the_cached_route(terminals):
    terminals((200, {"tracked": False}))
    key = ("http://terminals.test", agent_terminal.workspace_key(USER), "wanglabai", "default")
    agent_terminal._route_cache[key] = (float("inf"), "http://old", "old-key")
    assert not touch()
    assert key not in agent_terminal._route_cache


def test_passive_route_lookup_reuses_expired_route_without_discovery(terminals):
    session = terminals((404, {}))
    key = ("http://terminals.test", agent_terminal.workspace_key(USER), "wanglabai", "default")
    agent_terminal._route_cache[key] = (0, "http://existing", "existing-key")
    assert asyncio.run(agent_terminal.existing_agent_runtime_route(
        CONNECTION, user_id=USER, policy_id="wanglabai"
    )) == ("http://existing", "existing-key")
    assert not session.calls
    agent_terminal._route_cache.clear()
    assert asyncio.run(agent_terminal.existing_agent_runtime_route(
        CONNECTION, user_id=USER, policy_id="wanglabai"
    )) is None
    assert session.calls[0][1]["provision"] is False


def test_idle_watchers_share_absence_but_active_requests_provision_immediately(terminals):
    session = terminals((404, {"detail": "Executor is idle"}), (200, {
        "direct": True, "url": "http://new-executor", "api_key": "new-key",
    }))

    async def scenario():
        assert await asyncio.gather(*[
            agent_terminal.existing_agent_runtime_route(
                CONNECTION, user_id=USER, policy_id="wanglabai",
            ) for _ in range(5)
        ]) == [None] * 5
        assert len(session.calls) == 1
        assert await agent_terminal.resolve_agent_runtime_route(
            CONNECTION, user_id=USER, policy_id="wanglabai",
        ) == ("http://new-executor", "new-key")
        assert await agent_terminal.existing_agent_runtime_route(
            CONNECTION, user_id=USER, policy_id="wanglabai",
        ) == ("http://new-executor", "new-key")
        assert len(session.calls) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("status, payload", [
    (200, {"direct": False}), (404, {"detail": "Not Found"}), (405, {}), (501, {}),
])
def test_existing_browser_session_keeps_compatibility_proxy(terminals, status, payload):
    session = terminals((status, payload))
    assert asyncio.run(agent_terminal.existing_agent_runtime_route(
        CONNECTION, user_id=USER, policy_id="wanglabai", require_running=True,
    )) is None
    assert session.calls[0][1]["provision"] is False


def test_expired_browser_session_uses_shared_idle_observation(terminals):
    session = terminals((404, {"detail": "Executor is idle"}))
    async def observe():
        for _ in range(2):
            with pytest.raises(agent_terminal._WorkspaceExecutorIdle):
                await agent_terminal.existing_agent_runtime_route(
                    CONNECTION, user_id=USER, policy_id="wanglabai", require_running=True,
                )
    asyncio.run(observe())
    assert len(session.calls) == 1


def test_idle_route_observation_expires_without_hiding_real_failures(terminals, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(agent_terminal.time, "monotonic", lambda: now[0])
    session = terminals((404, {"detail": "Executor is idle"}), (503, {}), (200, {
        "direct": True, "url": "http://running-executor", "api_key": "key",
    }))
    async def lookup():
        return await agent_terminal.existing_agent_runtime_route(
            CONNECTION, user_id=USER, policy_id="wanglabai",
        )

    assert asyncio.run(lookup()) is None
    now[0] += agent_terminal.AGENT_ACTIVITY_TOUCH_INTERVAL_SECONDS
    assert asyncio.run(lookup()) is None
    assert asyncio.run(lookup()) == ("http://running-executor", "key")
    assert len(session.calls) == 3


def test_older_terminals_without_activity_endpoint_is_not_a_reprovision(terminals):
    terminals((404, {}))
    assert touch()


def test_ensure_agent_runtime_is_the_single_reprovision_path(monkeypatch):
    policy = AsyncMock()
    routes = AsyncMock(side_effect=[("http://stale", "k1"), ("http://fresh", "k2")])
    monkeypatch.setattr(agent_terminal, "ensure_agent_terminal_policy", policy)
    monkeypatch.setattr(agent_terminal, "resolve_agent_runtime_route", routes)
    monkeypatch.setattr(agent_terminal, "touch_agent_runtime_activity", AsyncMock(return_value=False))
    route = asyncio.run(agent_terminal.ensure_agent_runtime(CONNECTION, user_id=USER))
    assert route == ("http://fresh", "k2")
    policy.assert_awaited_once_with(CONNECTION)
    assert routes.await_args_list[0].kwargs["policy_id"] == "wanglabai"
    assert not routes.await_args_list[1].kwargs.get("force_refresh")


def test_callers_do_not_pair_policy_and_route_themselves():
    backend = _ROOT / "backend/open_webui"
    for relative in ("routers/agent_runtime.py", "routers/dsh_web.py", "utils/harness_runtime.py"):
        source = (backend / relative).read_text()
        assert "resolve_agent_runtime_route(" not in source, relative
        assert "ensure_agent_terminal_policy(" not in source, relative
