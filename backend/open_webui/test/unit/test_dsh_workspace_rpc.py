import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import ClientDisconnect, Request

from open_webui.routers import dsh_web


def _user():
    return SimpleNamespace(id="user-a", role="user")


def _context():
    return dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(user_id="user-a", chat={}),
        session=SimpleNamespace(
            id="agent-session-a",
            user_id="user-a",
            harness_session_id="dsh-a",
            model_id="model-a",
            context_state={},
        ),
    )


def _rpc_request(method: str, payload: dict, rpc_id: str = "rpc-a"):
    body = json.dumps(
        {
            "type": "client-request",
            "rpcId": rpc_id,
            "method": method,
            "payload": payload,
        }
    ).encode()
    return SimpleNamespace(
        method="POST",
        headers={},
        url=SimpleNamespace(query=""),
        body=lambda: asyncio.sleep(0, result=body),
    )


def _upload_request(directory: str, body: bytes) -> Request:
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/wanglab/dsh/chats/chat-a/_wangh/workspace/upload",
            "query_string": f"directory={directory}".encode(),
            "headers": [
                (b"content-type", b"multipart/form-data; boundary=wangh"),
                (b"content-length", str(len(body)).encode()),
            ],
        },
        receive=receive,
    )


def _json_request(payload: dict) -> Request:
    body = json.dumps(payload).encode()
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/wanglab/dsh/chats/chat-a/_wangh/workspace/write",
            "query_string": b"",
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        },
        receive=receive,
    )


def _result(response):
    return json.loads(response.body)["result"]


def _executor_target():
    return dsh_web.DshProxyTarget(
        base_url="http://executor.test/agent",
        headers={"Authorization": "Bearer route-key"},
        connection={},
        policy_id="policy-a",
        context_id="default",
        direct=True,
    )


@pytest.mark.asyncio
async def test_chat_workspace_upload_preserves_multipart_body_and_selected_directory(
    monkeypatch,
):
    context = _context()
    body = b"--wangh\r\ncontent-disposition: form-data; name=file\r\n\r\nhello\r\n--wangh--"
    request = _upload_request(f"{context.workspace_root}/reports", body)
    calls = []

    async def resolve(_request, _user, chat_id):
        assert chat_id == context.chat_id
        return context

    async def upload(proxied, user, directory, scope, *, session_id):
        calls.append((user.id, directory, scope, session_id, await proxied.body()))
        return {"path": "reports/notes.txt", "status": "ready"}

    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    monkeypatch.setattr(dsh_web, "upload_to_workspace", upload)

    result = await dsh_web.upload_dsh_chat_workspace_file(
        request,
        context.chat_id,
        _user(),
    )

    assert result == {"path": "reports/notes.txt", "status": "ready"}
    user_id, directory, scope, session_id, forwarded_body = calls[0]
    assert user_id == "user-a"
    assert directory == "reports"
    assert scope.root == context.workspace_root
    assert scope.project_id is None
    assert session_id == context.harness_session_id
    assert forwarded_body == body


@pytest.mark.asyncio
async def test_chat_workspace_upload_rejects_a_directory_outside_the_binding(
    monkeypatch,
):
    context = _context()

    async def resolve(_request, _user, _chat_id):
        return context

    async def reject_upload(*_args):
        raise AssertionError("an out-of-scope upload must not reach Terminal")

    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    monkeypatch.setattr(dsh_web, "upload_to_workspace", reject_upload)

    with pytest.raises(HTTPException) as error:
        await dsh_web.upload_dsh_chat_workspace_file(
            _upload_request("/tmp", b"multipart"),
            context.chat_id,
            _user(),
        )

    assert error.value.status_code == 400


@pytest.mark.parametrize(
    "method",
    [
        "session.generateTags",
        "skill.list",
        "skill.select",
        "tool.list",
        "tool.select",
    ],
)
def test_session_rpc_is_limited_to_the_chat_session(method):
    context = _context()
    allowed = {
        "rpcId": "metadata",
        "method": method,
        "payload": {"sessionId": "dsh-a"},
    }
    foreign = {
        **allowed,
        "payload": {"sessionId": "dsh-other"},
    }

    user = _user()
    assert dsh_web._validate_scoped_rpc_envelope(context, allowed, user) is None
    rejected = dsh_web._validate_scoped_rpc_envelope(context, foreign, user)
    result = _result(rejected)
    assert result["ok"] is False
    assert result["error"]["code"] == "session-not-found"


def test_dsh_title_refresh_is_disabled_for_openwebui_owned_titles():
    response = dsh_web._validate_scoped_rpc_envelope(
        _context(),
        {
            "rpcId": "title",
            "method": "session.refreshTitle",
            "payload": {"sessionId": "dsh-a"},
        },
        _user(),
    )

    result = _result(response)
    assert result["ok"] is False
    assert result["error"]["code"] == "title-host-owned"


def test_scoped_rpc_client_disconnect_finishes_without_contacting_upstream(
    monkeypatch,
):
    async def disconnected_body():
        raise ClientDisconnect()

    request = SimpleNamespace(
        method="POST",
        headers={},
        url=SimpleNamespace(query=""),
        body=disconnected_body,
    )

    async def reject_target_resolution(*_args, **_kwargs):
        raise AssertionError("a disconnected RPC must not contact an upstream")

    monkeypatch.setattr(dsh_web, "_resolve_target", reject_target_resolution)

    response = asyncio.run(
        dsh_web._proxy_http(
            request,
            "api/session.history",
            _user(),
            context=_context(),
        )
    )

    assert response.status_code == 499
    assert response.body == b""


def test_directory_rpc_uses_executor_and_caps_the_dsh_listing(monkeypatch):
    context = _context()
    target = _executor_target()
    calls = []
    list_attempts = 0
    raw_entries = [
        {
            "name": f"file-{index:04d}.txt",
            "type": "file",
            "size": index,
        }
        for index in range(dsh_web._WORKSPACE_DIRECTORY_MAX_ENTRIES + 1)
    ]

    async def resolve_terminal(*_args, **kwargs):
        assert kwargs == {"context_id": "default"}
        return target

    async def reject_shared_target(*_args, **_kwargs):
        raise AssertionError("workspace RPC must not use the shared DSH worker")

    async def terminal_http(
        given_target,
        method,
        path,
        terminal_id,
        *,
        payload=None,
        query=None,
        max_response_bytes=None,
    ):
        nonlocal list_attempts
        calls.append(
            (
                given_target,
                method,
                path,
                terminal_id,
                payload,
                query,
                max_response_bytes,
            )
        )
        if path == "files/list":
            list_attempts += 1
            if list_attempts == 1:
                return 404, b'{"detail":"Directory not found"}'
            return 200, json.dumps({"entries": raw_entries}).encode()
        return 200, b"{}"

    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_terminal)
    monkeypatch.setattr(dsh_web, "_resolve_target", reject_shared_target)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    response = asyncio.run(
        dsh_web._proxy_http(
            _rpc_request("host.listDirectory", {}),
            "api/host.listDirectory",
            _user(),
            context=context,
        )
    )

    result = _result(response)
    assert result["ok"] is True
    listing = result["value"]
    assert listing["path"] == context.workspace_root
    assert listing["home"] == context.workspace_root
    assert listing["crumbs"] == [
        {
            "name": context.workspace_root.rsplit("/", 1)[-1],
            "path": context.workspace_root,
            "hidden": False,
            "kind": "directory",
        }
    ]
    assert len(listing["entries"]) == dsh_web._WORKSPACE_DIRECTORY_MAX_ENTRIES
    assert listing["entries"][0] == {
        "name": "file-0000.txt",
        "path": f"{context.workspace_root}/file-0000.txt",
        "hidden": False,
        "kind": "file",
        "size": 0,
    }
    assert listing["truncated"] is True
    terminal_id = dsh_web._terminal_session_id(
        "user-a", context.chat_id, context.workspace_root
    )
    assert calls == [
        (
            target,
            "GET",
            "files/list",
            terminal_id,
            None,
            {"directory": context.workspace_root},
            None,
        ),
        (
            target,
            "POST",
            "files/mkdir",
            terminal_id,
            {"path": context.workspace_root},
            None,
            None,
        ),
        (
            target,
            "GET",
            "files/list",
            terminal_id,
            None,
            {"directory": context.workspace_root},
            None,
        ),
    ]


@pytest.mark.parametrize("first_result", [asyncio.TimeoutError(), (401, b"")])
def test_directory_rpc_refreshes_one_stale_executor_route(monkeypatch, first_result):
    context = _context()
    stale_target = _executor_target()
    fresh_target = dsh_web.DshProxyTarget(
        base_url="http://fresh-executor.test/agent",
        headers={"Authorization": "Bearer fresh-route-key"},
        connection=stale_target.connection,
        policy_id=stale_target.policy_id,
        context_id=stale_target.context_id,
        direct=True,
    )
    resolutions = []
    invalidations = []
    calls = []

    class Connector:
        closed = False

        def __init__(self):
            self.cleared = []

        def clear_dns_cache(self, *, host, port):
            self.cleared.append((host, port))

    connector = Connector()
    monkeypatch.setattr(
        dsh_web,
        "_proxy_sessions",
        {1: SimpleNamespace(connector=connector)},
    )

    async def resolve_terminal(*_args, **kwargs):
        resolutions.append(kwargs)
        return fresh_target if kwargs.get("force_refresh") else stale_target

    def invalidate(connection, **kwargs):
        invalidations.append((connection, kwargs))

    async def terminal_http(
        target,
        method,
        path,
        _terminal_id,
        *,
        payload=None,
        query=None,
        max_response_bytes=None,
    ):
        calls.append((target, method, path, payload, query, max_response_bytes))
        if target is stale_target:
            if isinstance(first_result, BaseException):
                raise first_result
            return first_result
        return 200, b'{"entries":[]}'

    async def reject_shared_target(*_args, **_kwargs):
        raise AssertionError("workspace retry must not use the shared DSH worker")

    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_terminal)
    monkeypatch.setattr(dsh_web, "invalidate_agent_runtime_route", invalidate)
    monkeypatch.setattr(dsh_web, "_resolve_target", reject_shared_target)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    response = asyncio.run(
        dsh_web._proxy_http(
            _rpc_request("host.listDirectory", {}),
            "api/host.listDirectory",
            _user(),
            context=context,
        )
    )

    assert _result(response)["ok"] is True
    assert resolutions == [
        {"context_id": "default"},
        {"context_id": "default", "force_refresh": True},
    ]
    assert invalidations == [
        (
            stale_target.connection,
            {
                "user_id": "user-a",
                "policy_id": "policy-a",
                "context_id": "default",
            },
        )
    ]
    assert [call[0] for call in calls] == [stale_target, fresh_target]
    assert connector.cleared == [("executor.test", 80)]


def test_directory_rpc_retries_a_stale_executor_route_only_once(monkeypatch):
    context = _context()
    stale_target = _executor_target()
    fresh_target = dsh_web.DshProxyTarget(
        base_url="http://fresh-executor.test/agent",
        headers={"Authorization": "Bearer fresh-route-key"},
        connection=stale_target.connection,
        policy_id=stale_target.policy_id,
        context_id=stale_target.context_id,
        direct=True,
    )
    resolutions = []
    calls = []

    async def resolve_terminal(*_args, **kwargs):
        resolutions.append(kwargs)
        return fresh_target if kwargs.get("force_refresh") else stale_target

    async def terminal_http(target, *_args, **_kwargs):
        calls.append(target)
        raise asyncio.TimeoutError()

    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_terminal)
    monkeypatch.setattr(
        dsh_web, "invalidate_agent_runtime_route", lambda *_a, **_k: None
    )
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    response = asyncio.run(
        dsh_web._proxy_http(
            _rpc_request("host.listDirectory", {}),
            "api/host.listDirectory",
            _user(),
            context=context,
        )
    )

    result = _result(response)
    assert result["ok"] is False
    assert result["error"]["code"] == "internal"
    assert resolutions == [
        {"context_id": "default"},
        {"context_id": "default", "force_refresh": True},
    ]
    assert calls == [stale_target, fresh_target]


def test_create_directory_probes_parent_then_creates_in_executor(monkeypatch):
    context = _context()
    target = _executor_target()
    calls = []

    async def resolve_terminal(*_args, **_kwargs):
        return target

    async def terminal_http(
        _target,
        method,
        path,
        _terminal_id,
        *,
        payload=None,
        query=None,
        max_response_bytes=None,
    ):
        calls.append((method, path, payload, query, max_response_bytes))
        if path == "files/list":
            return 200, b'{"entries":[]}'
        return 200, b"{}"

    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_terminal)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    response = asyncio.run(
        dsh_web._proxy_http(
            _rpc_request(
                "host.createDirectory",
                {"sessionId": "dsh-a", "path": ".", "name": "notes"},
            ),
            "api/host.createDirectory",
            _user(),
            context=context,
        )
    )

    assert _result(response) == {
        "ok": True,
        "value": {"path": f"{context.workspace_root}/notes"},
    }
    assert calls == [
        (
            "GET",
            "files/list",
            None,
            {"directory": context.workspace_root},
            None,
        ),
        (
            "POST",
            "files/mkdir",
            {"path": f"{context.workspace_root}/notes"},
            None,
            None,
        ),
    ]


def test_read_file_returns_the_dsh_file_view_from_executor(monkeypatch):
    context = _context()
    target = _executor_target()
    calls = []

    async def resolve_terminal(*_args, **_kwargs):
        return target

    async def terminal_http(
        _target,
        method,
        path,
        _terminal_id,
        *,
        payload=None,
        query=None,
        max_response_bytes=None,
    ):
        calls.append((method, path, payload, query, max_response_bytes))
        if path == "files/view":
            return 200, b"# Executor file\n"
        return 200, b"{}"

    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_terminal)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    response = asyncio.run(
        dsh_web._proxy_http(
            _rpc_request(
                "host.readFile",
                {"sessionId": "dsh-a", "path": "notes/readme.md"},
            ),
            "api/host.readFile",
            _user(),
            context=context,
        )
    )

    path = f"{context.workspace_root}/notes/readme.md"
    assert _result(response) == {
        "ok": True,
        "value": {
            "path": path,
            "mediaType": "text/markdown",
            "encoding": "utf8",
            "content": "# Executor file\n",
            "size": 16,
        },
    }
    assert calls[-1] == (
        "GET",
        "files/view",
        None,
        {"path": path},
        dsh_web._WORKSPACE_FILE_MAX_BYTES,
    )


def test_chat_workspace_write_uses_the_existing_executor(monkeypatch):
    context = _context()
    target = _executor_target()
    calls = []

    async def resolve_context(_request, _user, chat_id):
        assert chat_id == context.chat_id
        return context

    async def resolve_terminal(*_args, **_kwargs):
        return target

    async def terminal_http(
        _target,
        method,
        path,
        terminal_id,
        *,
        payload=None,
        query=None,
        max_response_bytes=None,
    ):
        calls.append((method, path, terminal_id, payload, query, max_response_bytes))
        return 200, json.dumps({"path": payload["path"], "size": 11}).encode()

    observed = []
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve_context)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_terminal)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)
    monkeypatch.setattr(dsh_web.StorageLedger, "observe_file", lambda **kwargs: observed.append(kwargs))

    result = asyncio.run(
        dsh_web.write_dsh_chat_workspace_file(
            _json_request({"path": "notes/readme.md", "content": "hello world"}),
            context.chat_id,
            _user(),
        )
    )

    path = f"{context.workspace_root}/notes/readme.md"
    assert result == {"path": path, "size": 11}
    assert calls == [
        (
            "POST",
            "files/write",
            dsh_web._terminal_session_id("user-a", context.chat_id, context.workspace_root),
            {"path": path, "content": "hello world"},
            None,
            None,
        )
    ]
    assert observed == []


def test_chat_workspace_write_rejects_a_path_outside_the_binding(monkeypatch):
    context = _context()
    monkeypatch.setattr(
        dsh_web, "_resolve_scoped_surface_context",
        lambda *_args: asyncio.sleep(0, result=context),
    )
    monkeypatch.setattr(
        dsh_web, "_resolve_terminal_target",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not resolve executor")),
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            dsh_web.write_dsh_chat_workspace_file(
                _json_request({"path": "/etc/passwd", "content": "no"}),
                context.chat_id,
                _user(),
            )
        )
    assert error.value.status_code == 400


@pytest.mark.parametrize(
    ("method", "payload", "error_code"),
    (
        (
            "host.listDirectory",
            {"path": "/etc"},
            "directory-outside-workspace",
        ),
        (
            "host.createDirectory",
            {"path": "/etc", "name": "notes"},
            "directory-outside-workspace",
        ),
        (
            "host.readFile",
            {"sessionId": "dsh-a", "path": "/etc"},
            "file-outside-workspace",
        ),
    ),
)
def test_workspace_rpc_rejects_paths_outside_the_fixed_chat_root(
    monkeypatch, method, payload, error_code
):
    async def resolve_terminal(*_args, **_kwargs):
        raise AssertionError("an outside path must be rejected before provisioning")

    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_terminal)
    response = asyncio.run(
        dsh_web._proxy_http(
            _rpc_request(method, payload),
            f"api/{method}",
            _user(),
            context=_context(),
        )
    )

    result = _result(response)
    assert result["ok"] is False
    assert result["error"]["code"] == error_code
    assert result["error"]["details"] == {"sessionId": "dsh-a", "path": "/etc"}


def test_terminal_http_encodes_query_and_stops_oversized_responses(monkeypatch):
    observed = {}

    class Content:
        async def readexactly(self, size):
            assert size == 5
            return b"12345"

    class Upstream:
        status = 200
        content = Content()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    class Session:
        def request(self, method, url, **kwargs):
            observed.update({"method": method, "url": url, **kwargs})
            return Upstream()

    async def get_proxy_session():
        return Session()

    monkeypatch.setattr(dsh_web, "_get_proxy_session", get_proxy_session)
    status_code, body = asyncio.run(
        dsh_web._terminal_http(
            _executor_target(),
            "GET",
            "files/view",
            "terminal-a",
            query={"path": "/home/user/workspace/a b.txt"},
            max_response_bytes=4,
        )
    )

    assert status_code == 413
    assert body == b""
    assert observed["method"] == "GET"
    assert (
        observed["url"]
        == "http://executor.test/files/view?path=%2Fhome%2Fuser%2Fworkspace%2Fa+b.txt"
    )
    assert observed["headers"]["X-Session-Id"] == "terminal-a"
