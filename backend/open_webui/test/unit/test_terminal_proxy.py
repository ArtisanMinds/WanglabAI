import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.requests import Request

from open_webui.utils.legacy_api import is_removed_api_path


def _load_terminal_module():
    class Groups:
        @staticmethod
        def get_groups_by_member_id(_user_id):
            return []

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
    query_string: bytes = b"",
    body: bytes = b"",
) -> Request:
    sent = False

    async def receive():
        nonlocal sent
        chunk = b"" if sent else body
        sent = True
        return {"type": "http.request", "body": chunk, "more_body": False}

    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": "/",
            "raw_path": b"/",
            "query_string": query_string,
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
        },
        receive=receive,
    )


def _agent_connection(**overrides):
    return {
        "id": "terminal-a",
        "url": "http://terminal.internal",
        "enabled": True,
        "auth_type": "bearer",
        "key": "private-terminal-key",
        "config": {"agent_policy_enabled": True},
        **overrides,
    }


def test_terminal_module_has_no_public_router():
    assert not hasattr(terminals, "router")

    main_source = (Path(__file__).parents[2] / "main.py").read_text()
    assert "include_router(terminals.router" not in main_source
    assert 'prefix="/api/v1/terminals"' not in main_source


def test_removed_capability_paths_are_tombstoned_before_spa_fallback():
    for path in (
        "/api/v1/terminals",
        "/api/v1/terminals/terminal-a/files/list",
        "/api/v1/terminals/terminal-a/files/write",
        "/api/v1/configs/terminal_servers",
        "/api/v1/configs/tool_servers/verify",
        "/api/v1/tools",
        "/api/v1/functions/function-a",
        "/api/v1/prompts",
        "/api/v1/skills/skill-a",
    ):
        assert is_removed_api_path(path) is True

    assert is_removed_api_path("/api/v1/wanglab/dsh/chats/chat-a/") is False
    assert is_removed_api_path("/api/v1/wanglab/agents/workspace/list") is False
    assert is_removed_api_path("/api/v1/wanglab/agents/workspace") is True
    assert is_removed_api_path("/api/v1/wanglab/agents/runtime/warmup") is True


def test_internal_gateway_has_an_explicit_workspace_path_allowlist():
    assert terminals._normalize_workspace_path("//files//list") == "files/list"
    assert terminals._normalize_workspace_path("files/list/batch") == "files/list/batch"
    assert terminals._normalize_workspace_path("workspace/status") == "workspace/status"
    assert terminals._normalize_workspace_path("workspace/storage/batch") == "workspace/storage/batch"

    for path in (
        "api/terminals",
        "api/v1/policies",
        "p/default/files/list",
        "health",
        "../files/list",
        "files/list/batch-extra",
        "files/list/batch/extra",
    ):
        try:
            terminals._normalize_workspace_path(path)
        except ValueError:
            pass
        else:
            raise AssertionError(f"legacy Terminal path was accepted: {path}")


def test_regular_terminal_headers_remove_browser_credentials_and_identity():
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
            _agent_connection(),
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


def test_terminal_http_session_is_reused_and_closed():
    session = MagicMock()
    session.closed = False
    session.close = AsyncMock()

    async def exercise_pool():
        terminals._terminal_http_session = session
        first = await terminals._get_terminal_http_session()
        second = await terminals._get_terminal_http_session()
        await terminals.close_terminal_proxy_sessions()
        return first, second

    first, second = asyncio.run(exercise_pool())
    assert first is session
    assert second is session
    session.close.assert_awaited_once_with()
    assert terminals._terminal_http_session is None


def test_non_agent_terminal_connection_is_never_proxied():
    request = _request([], connections=[_agent_connection(config={})])

    with patch.object(
        terminals, "_get_terminal_http_session", new=AsyncMock()
    ) as upstream:
        response = asyncio.run(
            terminals.proxy_terminal(
                "terminal-a", "files/list", request, SimpleNamespace(id="user-a")
            )
        )

    assert response.status_code == 404
    upstream.assert_not_awaited()


@pytest.mark.parametrize("path", [
    "api/v1/policies", "files/list/batch-extra", "files/list/batch/extra",
    "files/write/extra", "../files/write",
])
def test_disallowed_terminal_path_is_rejected_before_upstream_access(path):
    request = _request([], connections=[_agent_connection()])

    with patch.object(
        terminals, "_get_terminal_http_session", new=AsyncMock()
    ) as upstream:
        response = asyncio.run(
            terminals.proxy_terminal(
                "terminal-a",
                path,
                request,
                SimpleNamespace(id="user-a"),
            )
        )

    assert response.status_code == 404
    upstream.assert_not_awaited()


@pytest.mark.parametrize("method,path,query_string,body", [
    ("GET", "files/list", b"directory=%2Fhome%2Fuser%2Fworkspace", b""),
    ("POST", "files/list/batch", b"", b'{"directories":[]}'),
    ("POST", "files/write", b"", b'{"path":"/home/user/workspace/notes.txt","content":"edited text"}'),
])
def test_allowlisted_workspace_request_uses_internal_agent_route_and_key(method, path, query_string, body):
    connection = _agent_connection()
    request = _request(
        [(b"x-user-id", b"forged-user"), (b"x-workspace-id", b"forged-workspace"),
         (b"authorization", b"Bearer browser-token"), (b"cookie", b"session=browser-cookie"),
         (b"content-type", b"application/json")],
        method=method,
        connections=[connection],
        query_string=query_string,
        body=body,
    )
    upstream_response = SimpleNamespace(
        status=200,
        headers={"Content-Type": "application/json"},
        content=SimpleNamespace(iter_chunked=lambda _size: _empty_chunks()),
        release=MagicMock(),
    )
    session = SimpleNamespace(request=AsyncMock(return_value=upstream_response))

    class AgentTerminalPolicyError(RuntimeError):
        pass

    agent_terminal = types.ModuleType("open_webui.utils.agent_terminal")
    agent_terminal.AgentTerminalPolicyError = AgentTerminalPolicyError
    agent_terminal.ensure_agent_terminal_policy = AsyncMock()
    agent_workspace = types.ModuleType("open_webui.utils.agent_workspace")
    agent_workspace.agent_terminal_base_url = lambda _connection: "http://agent.internal"
    agent_workspace.workspace_headers = lambda *_args, **_kwargs: {
        "X-User-Id": "derived-user",
        "X-Workspace-Id": "derived-workspace",
    }

    with patch.dict(
        sys.modules,
        {
            agent_terminal.__name__: agent_terminal,
            agent_workspace.__name__: agent_workspace,
        },
    ), patch.object(
        terminals,
        "_get_terminal_http_session",
        new=AsyncMock(return_value=session),
    ):
        async def forward():
            response = await terminals.proxy_terminal(
                "terminal-a", path, request, SimpleNamespace(id="user-a")
            )
            streamed = session.request.await_args.kwargs["data"]
            forwarded = b"".join([chunk async for chunk in streamed]) if streamed is not None else b""
            return response, forwarded

        response, forwarded_body = asyncio.run(forward())

    assert response.status_code == 200
    session.request.assert_awaited_once()
    kwargs = session.request.await_args.kwargs
    assert kwargs["method"] == method
    expected_url = f"http://agent.internal/{path}"
    if query_string:
        expected_url += f"?{query_string.decode()}"
    assert kwargs["url"] == expected_url
    assert kwargs["headers"]["Authorization"] == "Bearer private-terminal-key"
    assert kwargs["headers"]["X-User-Id"] == "derived-user"
    assert kwargs["headers"]["X-Workspace-Id"] == "derived-workspace"
    assert kwargs["headers"]["content-type"] == "application/json"
    assert "cookie" not in kwargs["headers"] and kwargs["cookies"] == {}
    assert "authorization" not in kwargs["headers"]
    assert "x-user-id" not in kwargs["headers"] and "x-workspace-id" not in kwargs["headers"]
    assert forwarded_body == body
    agent_terminal.ensure_agent_terminal_policy.assert_awaited_once_with(connection)


async def _empty_chunks():
    if False:
        yield b""
