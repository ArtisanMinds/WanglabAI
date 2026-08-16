import asyncio
import importlib.util
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from starlette.requests import Request


def _load_terminal_module():
    async def get_verified_user():
        return None

    class Groups:
        @staticmethod
        def get_groups_by_member_id(_user_id):
            return []

    auth = types.ModuleType("open_webui.utils.auth")
    auth.get_verified_user = get_verified_user
    access_control = types.ModuleType("open_webui.utils.access_control")
    access_control.has_connection_access = lambda *_args: True
    groups = types.ModuleType("open_webui.models.groups")
    groups.Groups = Groups

    module_path = Path(__file__).parents[2] / "routers" / "terminals.py"
    spec = importlib.util.spec_from_file_location(
        "_terminal_router_under_test", module_path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    with patch.dict(
        sys.modules,
        {
            auth.__name__: auth,
            access_control.__name__: access_control,
            groups.__name__: groups,
        },
    ):
        spec.loader.exec_module(module)
    return module


terminals = _load_terminal_module()


def _request(
    headers: list[tuple[bytes, bytes]],
    *,
    method: str = "GET",
    connections: list[dict] | None = None,
) -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 1234),
            "server": ("test", 80),
            "app": SimpleNamespace(
                state=SimpleNamespace(
                    config=SimpleNamespace(
                        TERMINAL_SERVER_CONNECTIONS=connections or []
                    )
                )
            ),
        }
    )


def test_regular_terminal_headers_preserve_session_and_verified_user():
    request = _request(
        [
            (b"host", b"webui.test"),
            (b"authorization", b"Bearer browser-token"),
            (b"cookie", b"session=secret"),
            (b"x-user-id", b"forged-user"),
            (b"x-session-id", b"chat-1"),
            (b"content-type", b"application/json"),
        ]
    )

    headers = terminals._upstream_headers(
        request,
        "verified-user",
        {"auth_type": "bearer", "config": {}},
    )

    assert headers["X-User-Id"] == "verified-user"
    assert headers["x-session-id"] == "chat-1"
    assert headers["content-type"] == "application/json"
    assert "host" not in headers
    assert "authorization" not in headers
    assert "cookie" not in headers


def test_agent_terminal_headers_use_server_derived_workspace_identity():
    request = _request(
        [
            (b"x-agent-run-id", b"run-1"),
            (b"x-agent-job-id", b"job-1"),
            (b"x-session-id", b"agent-session-1"),
            (b"x-user-id", b"forged-user"),
            (b"x-workspace-id", b"forged-workspace"),
            (b"x-agent-cpu-cores", b"999"),
        ]
    )
    workspace = {
        "X-User-Id": "full-sha256",
        "X-Workspace-Id": "full-sha256",
        "X-Session-Id": "agent-session-1",
    }

    agent_workspace = types.ModuleType("open_webui.utils.agent_workspace")
    workspace_headers = MagicMock(return_value=workspace)
    agent_workspace.workspace_headers = workspace_headers
    with patch.dict(sys.modules, {agent_workspace.__name__: agent_workspace}):
        headers = terminals._upstream_headers(
            request,
            "verified-user",
            {
                "auth_type": "bearer",
                "config": {"agent_policy_enabled": True},
            },
        )

    workspace_headers.assert_called_once_with(
        "verified-user",
        identity_user_id=None,
        session_id="agent-session-1",
        context_id="default",
    )
    assert headers["X-User-Id"] == "full-sha256"
    assert headers["X-Workspace-Id"] == "full-sha256"
    assert "x-agent-cpu-cores" not in headers


def test_session_agent_headers_keep_authenticated_identity():
    request = _request([(b"x-agent-run-id", b"run-1")])
    workspace = {
        "X-User-Id": "verified-user",
        "X-Workspace-Id": "full-sha256",
    }

    agent_workspace = types.ModuleType("open_webui.utils.agent_workspace")
    workspace_headers = MagicMock(return_value=workspace)
    agent_workspace.workspace_headers = workspace_headers
    with patch.dict(sys.modules, {agent_workspace.__name__: agent_workspace}):
        headers = terminals._upstream_headers(
            request,
            "verified-user",
            {
                "auth_type": "session",
                "config": {"agent_policy_enabled": True},
            },
        )

    workspace_headers.assert_called_once_with(
        "verified-user",
        identity_user_id="verified-user",
        session_id=None,
        context_id="default",
    )
    assert headers["X-User-Id"] == "verified-user"
    assert headers["X-Workspace-Id"] == "full-sha256"


def test_streamed_response_releases_upstream_synchronously():
    class Content:
        async def iter_chunked(self, _size):
            yield b"first"
            yield b"second"

    response = MagicMock()
    response.content = Content()

    async def collect():
        return [chunk async for chunk in terminals._response_body(response)]

    assert asyncio.run(collect()) == [b"first", b"second"]
    response.release.assert_called_once_with()


def test_terminal_http_session_is_reused():
    session = MagicMock()
    session.closed = False

    async def get_twice():
        terminals._terminal_http_session = session
        first = await terminals._get_terminal_http_session()
        second = await terminals._get_terminal_http_session()
        return first, second

    try:
        first, second = asyncio.run(get_twice())
    finally:
        terminals._terminal_http_session = None

    assert first is session
    assert second is session


def test_terminal_management_paths_are_not_user_proxy_paths():
    assert terminals._is_terminal_management_path("api/v1/policies") is True
    assert terminals._is_terminal_management_path("/api//v1/terminals/refresh") is True
    assert terminals._is_terminal_management_path("p/unlimited/files/list") is True
    assert terminals._is_terminal_management_path("api/config") is False
    assert terminals._is_terminal_management_path("files/list") is False


def test_signed_terminal_session_is_bound_to_server_and_user():
    session_id = terminals._new_terminal_session_id("terminal-a", "user-a")

    assert terminals._owns_terminal_session(session_id, "terminal-a", "user-a") is True
    assert terminals._owns_terminal_session(session_id, "terminal-b", "user-a") is False
    assert terminals._owns_terminal_session(session_id, "terminal-a", "user-b") is False
    assert (
        terminals._owns_terminal_session("legacy-session", "terminal-a", "user-a")
        is False
    )


def test_rewritten_terminal_response_headers_drop_stale_content_length():
    headers = {
        "Content-Type": "application/json",
        "Content-Length": "999",
        "ETag": '"upstream"',
        "Connection": "keep-alive",
    }

    filtered = terminals._rewritten_response_headers(headers)

    assert filtered == {"Content-Type": "application/json", "ETag": '"upstream"'}


def test_agent_default_only_selects_policy_enabled_terminal():
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(
                    TERMINAL_SERVER_CONNECTIONS=[
                        {
                            "id": "regular",
                            "url": "http://regular",
                            "enabled": True,
                            "config": {},
                        },
                        {
                            "id": "agent-a",
                            "url": "http://agent-a",
                            "enabled": True,
                            "config": {"agent_policy_enabled": True},
                        },
                        {
                            "id": "agent-b",
                            "url": "http://agent-b",
                            "enabled": True,
                            "config": {"agent_policy_enabled": True},
                        },
                    ]
                )
            )
        )
    )
    user = SimpleNamespace(id="user-a")

    with patch.object(terminals, "AGENT_DEFAULT_TERMINAL_ID", "regular"):
        result = asyncio.run(terminals.list_terminal_servers(request, user))
    defaults = [item["id"] for item in result if item["agent_default"]]
    assert defaults == ["agent-a"]

    with patch.object(terminals, "AGENT_DEFAULT_TERMINAL_ID", "agent-b"):
        result = asyncio.run(terminals.list_terminal_servers(request, user))
    defaults = [item["id"] for item in result if item["agent_default"]]
    assert defaults == ["agent-b"]


def test_disabled_terminal_connection_returns_not_found_without_proxying():
    connection = {
        "id": "terminal-a",
        "url": "http://terminal.internal",
        "enabled": False,
    }
    request = _request([], connections=[connection])

    with patch.object(
        terminals, "_get_terminal_http_session", new=AsyncMock()
    ) as upstream:
        response = asyncio.run(
            terminals.proxy_terminal(
                "terminal-a", "health", request, SimpleNamespace(id="user-a")
            )
        )

    assert response.status_code == 404
    upstream.assert_not_awaited()


def test_terminal_management_api_is_not_proxied():
    connection = {
        "id": "terminal-a",
        "url": "http://terminal.internal",
        "enabled": True,
        "auth_type": "bearer",
    }
    request = _request([], connections=[connection])

    with patch.object(
        terminals, "_get_terminal_http_session", new=AsyncMock()
    ) as upstream:
        response = asyncio.run(
            terminals.proxy_terminal(
                "terminal-a",
                "api/v1/policies",
                request,
                SimpleNamespace(id="user-a"),
            )
        )

    assert response.status_code == 404
    upstream.assert_not_awaited()


def test_http_terminal_session_is_not_accessible_to_another_user():
    connection = {
        "id": "terminal-a",
        "url": "http://terminal.internal",
        "enabled": True,
        "auth_type": "bearer",
    }
    foreign_session = terminals._new_terminal_session_id("terminal-a", "user-b")

    for method in ("GET", "DELETE"):
        request = _request([], method=method, connections=[connection])
        with patch.object(
            terminals, "_get_terminal_http_session", new=AsyncMock()
        ) as upstream:
            response = asyncio.run(
                terminals.proxy_terminal(
                    "terminal-a",
                    f"api/terminals/{foreign_session}",
                    request,
                    SimpleNamespace(id="user-a"),
                )
            )

        assert response.status_code == 404
        upstream.assert_not_awaited()


def test_terminal_list_only_returns_sessions_owned_by_current_user():
    connection = {
        "id": "terminal-a",
        "url": "http://terminal.internal",
        "enabled": True,
        "auth_type": "bearer",
        "key": "internal-key",
    }
    owned = terminals._new_terminal_session_id("terminal-a", "user-a")
    foreign = terminals._new_terminal_session_id("terminal-a", "user-b")
    upstream_response = SimpleNamespace(
        status=200,
        headers={"Content-Type": "application/json", "Content-Length": "999"},
        read=AsyncMock(
            return_value=json.dumps(
                [{"id": owned}, {"id": foreign}, {"id": "legacy-session"}]
            ).encode()
        ),
        release=MagicMock(),
    )
    session = SimpleNamespace(request=AsyncMock(return_value=upstream_response))
    request = _request([], connections=[connection])

    with patch.object(
        terminals,
        "_get_terminal_http_session",
        new=AsyncMock(return_value=session),
    ):
        response = asyncio.run(
            terminals.proxy_terminal(
                "terminal-a",
                "api/terminals",
                request,
                SimpleNamespace(id="user-a"),
            )
        )

    assert response.status_code == 200
    assert json.loads(response.body) == [{"id": owned}]
    assert int(response.headers["content-length"]) == len(response.body)
    assert response.headers["content-length"] != "999"


def test_websocket_terminal_session_is_not_accessible_to_another_user():
    ws = SimpleNamespace(accept=AsyncMock(), close=AsyncMock())
    user = SimpleNamespace(id="user-a")
    connection = {
        "id": "terminal-a",
        "url": "http://terminal.internal",
        "enabled": True,
        "auth_type": "bearer",
    }
    foreign_session = terminals._new_terminal_session_id("terminal-a", "user-b")

    with (
        patch.object(
            terminals,
            "_resolve_authenticated_connection",
            new=AsyncMock(return_value=(user, connection, {})),
        ),
        patch.object(
            terminals, "_get_terminal_ws_session", new=AsyncMock()
        ) as upstream,
    ):
        asyncio.run(terminals.ws_terminal(ws, "terminal-a", foreign_session))

    ws.close.assert_awaited_once_with(code=4004, reason="Terminal session not found")
    upstream.assert_not_awaited()
