"""Focused tests for the server-side direct Agent route handshake.

Keep this module independent of the full OpenWebUI application import graph:
the route helper only needs environment constants and ``workspace_key``.
That makes the fallback/security contract testable in a minimal unit runner.
"""

import asyncio
import hashlib
import importlib.util
import sys
import types
from pathlib import Path


def _load_helper():
    env = types.ModuleType("open_webui.env")
    for name, value in {
        "AGENT_DEFAULT_TERMINAL_ID": "",
        "AGENT_EXECUTOR_MAX_ACTIVE_PER_USER": 1,
        "AGENT_IDLE_TIMEOUT_MINUTES": 30,
        "AGENT_HARNESS_PUBLIC_GATEWAY_URL": "http://webui:8080",
        "AGENT_MAX_CONCURRENT_JOBS_PER_USER": 1,
        "AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES": 30,
        "AGENT_TERMINAL_IMAGE": "wanglabai",
        "AGENT_TERMINAL_POLICY_AUTOCONFIGURE": True,
        "AGENT_TERMINAL_POLICY_ID": "wanglab-candidate",
        "AGENT_USER_CPU_CORES": 4,
        "AGENT_USER_MEMORY_BYTES": 4 * 1024**3,
        "AGENT_WORKSPACE_QUOTA_BYTES": 2 * 1024**3,
    }.items():
        setattr(env, name, value)

    workspace = types.ModuleType("open_webui.utils.agent_workspace")
    workspace.AGENT_WORKSPACE_ROOT = "/home/user/workspace"
    workspace.workspace_key = lambda user_id: hashlib.sha256(
        user_id.encode("utf-8")
    ).hexdigest()

    module_path = Path(__file__).parents[2] / "utils" / "agent_terminal.py"
    spec = importlib.util.spec_from_file_location(
        "_agent_terminal_route_helper_under_test", module_path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with _patched_modules(
        {
            "open_webui.env": env,
            "open_webui.utils.agent_workspace": workspace,
        }
    ):
        spec.loader.exec_module(module)
    return module


class _PatchedModules:
    def __init__(self, replacements):
        self.replacements = replacements
        self.previous = {}

    def __enter__(self):
        for name, module in self.replacements.items():
            self.previous[name] = sys.modules.get(name)
            sys.modules[name] = module

    def __exit__(self, *_args):
        for name, previous in self.previous.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def _patched_modules(replacements):
    return _PatchedModules(replacements)


class _Response:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self, **_kwargs):
        return self.payload


class _Session:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def close(self):
        self.closed = True

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def test_direct_route_sends_hashed_workspace_identity(monkeypatch):
    helper = _load_helper()
    session = _Session(
        _Response(
            {
                "direct": True,
                "url": "http://agent-user:8000/",
                "api_key": "agent-key",
            }
        )
    )
    monkeypatch.setattr(helper.aiohttp, "ClientSession", lambda **_kwargs: session)

    result = asyncio.run(
        helper.resolve_agent_runtime_route(
            {
                "url": "http://terminals:3000/",
                "auth_type": "Bearer",
                "key": "terminal-admin-key",
            },
            user_id="user-1",
            policy_id="wanglab-candidate",
            context_id="project-a",
        )
    )

    assert result == ("http://agent-user:8000", "agent-key")
    url, kwargs = session.calls[0]
    assert url == "http://terminals:3000/api/v1/agent-runtime/route"
    assert kwargs["headers"]["Authorization"] == "Bearer terminal-admin-key"
    assert kwargs["json"] == {
        "user_id": hashlib.sha256(b"user-1").hexdigest(),
        "policy_id": "wanglab-candidate",
        "context_id": "project-a",
    }


def test_direct_route_returns_none_when_proxy_is_required(monkeypatch):
    helper = _load_helper()
    session = _Session(_Response({"direct": False, "url": None, "api_key": None}))
    monkeypatch.setattr(helper.aiohttp, "ClientSession", lambda **_kwargs: session)

    result = asyncio.run(
        helper.resolve_agent_runtime_route(
            {"url": "http://terminals:3000", "key": "terminal-admin-key"},
            user_id="user-1",
            policy_id="wanglab-candidate",
        )
    )

    assert result is None


def test_direct_route_reuses_short_lived_per_user_cache(monkeypatch):
    helper = _load_helper()
    session = _Session(
        _Response(
            {
                "direct": True,
                "url": "http://agent-user:8000",
                "api_key": "agent-key",
            }
        )
    )
    monkeypatch.setattr(helper.aiohttp, "ClientSession", lambda **_kwargs: session)
    connection = {"url": "http://terminals:3000", "key": "terminal-admin-key"}

    first = asyncio.run(
        helper.resolve_agent_runtime_route(
            connection,
            user_id="user-1",
            policy_id="wanglab-candidate",
        )
    )
    second = asyncio.run(
        helper.resolve_agent_runtime_route(
            connection,
            user_id="user-1",
            policy_id="wanglab-candidate",
        )
    )

    assert first == second == ("http://agent-user:8000", "agent-key")
    assert len(session.calls) == 1


def test_direct_route_cache_can_be_invalidated_after_container_rotation(monkeypatch):
    helper = _load_helper()
    session = _Session(
        _Response(
            {
                "direct": True,
                "url": "http://agent-user:8000",
                "api_key": "agent-key",
            }
        )
    )
    monkeypatch.setattr(helper.aiohttp, "ClientSession", lambda **_kwargs: session)
    connection = {"url": "http://terminals:3000", "key": "terminal-admin-key"}

    asyncio.run(
        helper.resolve_agent_runtime_route(
            connection,
            user_id="user-1",
            policy_id="wanglab-candidate",
        )
    )
    helper.invalidate_agent_runtime_route(
        connection,
        user_id="user-1",
        policy_id="wanglab-candidate",
    )
    asyncio.run(
        helper.resolve_agent_runtime_route(
            connection,
            user_id="user-1",
            policy_id="wanglab-candidate",
        )
    )

    assert len(session.calls) == 2


def test_direct_route_does_not_call_untrusted_connection(monkeypatch):
    helper = _load_helper()
    called = False

    def unexpected_session(**_kwargs):
        nonlocal called
        called = True
        raise AssertionError("session auth must use the compatibility proxy")

    monkeypatch.setattr(helper.aiohttp, "ClientSession", unexpected_session)

    result = asyncio.run(
        helper.resolve_agent_runtime_route(
            {"url": "http://terminals:3000", "auth_type": "session"},
            user_id="user-1",
            policy_id="wanglab-candidate",
        )
    )

    assert result is None
    assert called is False


def test_direct_route_reuses_shared_http_session_for_forced_refreshes(monkeypatch):
    helper = _load_helper()
    sessions = []

    def new_session(**_kwargs):
        session = _Session(
            _Response(
                {
                    "direct": True,
                    "url": "http://agent-user:8000",
                    "api_key": "agent-key",
                }
            )
        )
        sessions.append(session)
        return session

    monkeypatch.setattr(helper.aiohttp, "ClientSession", new_session)
    connection = {"url": "http://terminals:3000", "key": "terminal-admin-key"}

    async def exercise():
        await helper.resolve_agent_runtime_route(
            connection,
            user_id="user-1",
            policy_id="wanglab-candidate",
            force_refresh=True,
        )
        await helper.resolve_agent_runtime_route(
            connection,
            user_id="user-1",
            policy_id="wanglab-candidate",
            force_refresh=True,
        )
        await helper.close_agent_terminal_http_sessions()

    asyncio.run(exercise())

    assert len(sessions) == 1
    assert len(sessions[0].calls) == 2
    assert sessions[0].closed is True
