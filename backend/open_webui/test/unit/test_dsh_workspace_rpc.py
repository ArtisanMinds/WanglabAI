import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from fastapi import HTTPException
from starlette.requests import ClientDisconnect, Request

from open_webui.routers import agent_files, dsh_web
from open_webui.utils.dsh_workspace_cache import WorkspaceListingCache


@pytest.fixture(autouse=True)
def isolated_directory_cache(monkeypatch):
    monkeypatch.setattr(dsh_web, "_workspace_listing_cache", WorkspaceListingCache())
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    monkeypatch.setattr(dsh_web, "_workspace_upload_lifecycle", Mock())


@pytest.mark.asyncio
async def test_native_file_list_includes_recorded_upload_time_in_one_metadata_query(monkeypatch):
    context = _context()
    monkeypatch.setattr(dsh_web, "_current_draft_workspace_context", AsyncMock(return_value=context))
    resource = SimpleNamespace(path=context.workspace_root + "/docs", view_path=context.workspace_root + "/docs",
                               scope=SimpleNamespace(root=context.workspace_root))
    monkeypatch.setattr(dsh_web, "_resolved_folder_resource_path", AsyncMock(return_value=resource))
    upstream = AsyncMock(return_value=dsh_web._rpc_ok("files", {"entries": [
        {"name": "notes.md", "kind": "file", "size": 12, "modified": 200},
        {"name": "generated.md", "kind": "file", "modified": 300},
    ], "truncated": False}))
    monkeypatch.setattr(dsh_web, "_proxy_executor_host_rpc", upstream)
    sources = Mock(return_value={"docs/notes.md": {"id": "upload", "created_at": 100}})
    monkeypatch.setattr(dsh_web, "_stored_file_sources", sources)
    response = await dsh_web._proxy_workspace_resource(SimpleNamespace(), _user(), context, {
        "rpcId": "files", "method": "workspaceFiles.list", "payload": {"path": resource.path},
    })
    assert _result(response)["value"]["entries"] == [
        {"name": "generated.md", "type": "file", "modified": 300},
        {"name": "notes.md", "type": "file", "size": 12, "modified": 200, "uploaded_at": 100},
    ]
    sources.assert_called_once_with(str(_user().id), context.workspace_root)
    upstream.assert_awaited_once()


@pytest.mark.asyncio
async def test_file_comparison_uses_authenticated_chat_root(monkeypatch):
    context = _context()
    target = object()
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=target))
    upstream = AsyncMock(return_value=(200, b'{"hunks":[]}'))
    monkeypatch.setattr(dsh_web, "_terminal_http", upstream)
    async def receive():
        await asyncio.Event().wait()
    result = await dsh_web.compare_dsh_workspace_files(
        SimpleNamespace(receive=receive), context.chat_id,
        dsh_web.DshFileCompareForm(original="old.docx", revised="new.docx"), _user(),
    )
    assert result.status_code == 200
    assert upstream.call_args.kwargs["payload"] == {
        "original": context.workspace_root + "/old.docx",
        "revised": context.workspace_root + "/new.docx",
        "root": context.workspace_root, "ignore_whitespace": False,
    }


@pytest.mark.asyncio
async def test_file_comparison_rejects_paths_outside_chat_before_provisioning(monkeypatch):
    context = _context()
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    resolve = AsyncMock()
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve)
    with pytest.raises(HTTPException) as error:
        await dsh_web.compare_dsh_workspace_files(
            SimpleNamespace(), context.chat_id,
            dsh_web.DshFileCompareForm(original="../../other-user.txt", revised="new.txt"), _user(),
        )
    assert error.value.status_code == 400
    resolve.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelled_comparison_closes_the_upstream_request(monkeypatch):
    context = _context()
    started = asyncio.Event()
    cancelled = asyncio.Event()
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=object()))
    async def upstream(*args, **kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    async def receive():
        await started.wait()
        return {"type": "http.disconnect"}
    monkeypatch.setattr(dsh_web, "_terminal_http", upstream)
    with pytest.raises(HTTPException) as error:
        await dsh_web.compare_dsh_workspace_files(
            SimpleNamespace(receive=receive), context.chat_id,
            dsh_web.DshFileCompareForm(original="a.txt", revised="b.txt"), _user(),
        )
    assert error.value.status_code == 499
    assert cancelled.is_set()


def _user():
    return SimpleNamespace(id="user-a", role="user")


@pytest.mark.parametrize("prefix", ["", "./"])
@pytest.mark.parametrize("workspace_root", [None,
    "/home/user/workspace/.wangh/chats/1ff0af8d25806c8f4491eae9b511dbe5f406f58dc09badaaa7f834cbe918fed3",
    "/home/user/workspace/.projects/12",
])
def test_model_workspace_root_link_and_session_relative_link_resolve_to_the_same_file(prefix, workspace_root):
    context = _context()
    if workspace_root is not None:
        context.session.context_state["workspace_root"] = workspace_root
    root_relative = context.workspace_root.removeprefix(dsh_web.AGENT_WORKSPACE_ROOT + "/")
    ordinary = dsh_web._folder_resource_path(context, _user(), None, "translation_zh_v3.tex")
    model_link = dsh_web._folder_resource_path(context, _user(), None,
        prefix + root_relative + "/translation_zh_v3.tex")
    assert model_link == ordinary
    assert model_link.path == context.workspace_root + "/translation_zh_v3.tex"


@pytest.mark.parametrize("path", [
    ".wangh/chats/another-chat/private.tex",
    ".folders/unrelated/private.tex",
    ".projects/999/private.tex",
])
def test_model_workspace_root_links_keep_existing_session_access_checks(path):
    assert dsh_web._folder_resource_path(_context(), _user(), None, path) is None


@pytest.mark.asyncio
async def test_model_link_stat_reads_the_created_file_without_a_second_session_prefix(monkeypatch):
    context = _context()
    monkeypatch.setattr(dsh_web, "_current_draft_workspace_context", AsyncMock(return_value=context))
    opened = AsyncMock(return_value=SimpleNamespace(status=200,
        headers={"content-length": "42", "etag": '"version"'}, release=Mock()))
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opened)
    path = context.workspace_root.removeprefix(dsh_web.AGENT_WORKSPACE_ROOT + "/") + "/translation_zh_v3.tex"
    response = await dsh_web._proxy_workspace_resource(SimpleNamespace(), _user(), context, {
        "rpcId": "stat", "method": "workspaceFiles.stat", "payload": {"path": path},
    })
    assert _result(response)["ok"] is True
    assert _result(response)["value"]["absolutePath"] == context.workspace_root + "/translation_zh_v3.tex"
    opened.assert_awaited_once()
    assert opened.call_args.args[3] == context.workspace_root + "/translation_zh_v3.tex"


@pytest.mark.asyncio
@pytest.mark.parametrize("spelling", ["session", "executor", "dot-executor", "absolute"])
async def test_model_file_link_reads_text_through_the_public_rpc_route(monkeypatch, spelling):
    context = _context()
    absolute = context.workspace_root + "/translation_zh_v3.tex"
    executor_relative = absolute.removeprefix(dsh_web.AGENT_WORKSPACE_ROOT + "/")
    path = {"session": "translation_zh_v3.tex", "executor": executor_relative,
        "dot-executor": "./" + executor_relative, "absolute": absolute}[spelling]
    content = "\\section{中文译文}\n".encode()

    async def chunks(_size):
        yield content

    source = SimpleNamespace(status=200, headers={"content-length": str(len(content)), "etag": '"translated"'},
        content=SimpleNamespace(iter_chunked=chunks), release=Mock())
    opening = AsyncMock(return_value=source)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opening)
    response = await dsh_web._proxy_http(
        _rpc_request("workspaceFiles/read", {"workspaceFileScopeId": "dsh-a", "path": path, "range": {}}),
        "api/workspaceFiles/read", _user(), context=context)

    assert _result(response)["value"]["text"] == content.decode()
    assert _result(response)["value"]["absolutePath"] == absolute
    assert opening.await_args.args[3] == absolute
    assert opening.await_args.kwargs["workspace_root"] == context.workspace_root
    source.release.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [
    ".wangh/chats/other-chat/translation_zh_v3.tex",
    ".wangh/chats/current/../other-chat/translation_zh_v3.tex",
    ".projects/999/translation_zh_v3.tex",
    "/1ff0af8d25806c8f4491eae9b511dbe5f406f58dc09badaaa7f834cbe918fed3/translation_zh_v3.tex",
])
async def test_model_file_link_rpc_rejects_unbound_roots_before_reading(monkeypatch, path):
    opening = AsyncMock(side_effect=AssertionError("An unbound path must not reach the Executor"))
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opening)
    response = await dsh_web._proxy_http(
        _rpc_request("workspaceFiles/read", {"workspaceFileScopeId": "dsh-a", "path": path, "range": {}}),
        "api/workspaceFiles/read", _user(), context=_context())

    assert _result(response)["error"]["code"] == "workspace-file/outside-workspace"
    opening.assert_not_awaited()


def test_workspace_listing_preserves_modification_time_and_rejects_nonfinite_values():
    context = _context()
    entries, truncated = dsh_web._workspace_directory_entries(context, context.workspace_root, [
        {"name": "file.md", "type": "file", "modified": 1_700_000_000.5},
        {"name": "invalid.md", "type": "file", "modified": float("nan")},
        {"name": "bool.md", "type": "file", "modified": True},
    ])
    assert not truncated
    assert entries[0]["modified"] == 1_700_000_000.5
    assert "modified" not in entries[1]
    assert "modified" not in entries[2]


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


@pytest.mark.asyncio
@pytest.mark.parametrize('shared', [False, True])
async def test_workspace_search_uses_selected_root_and_existing_file_scope(monkeypatch, shared):
    context = _context()
    scope = dsh_web.WorkspaceScope('user-a', None, None, '/home/user/workspace/.folders/selected',
        history_roots=(context.workspace_root,)) if shared else None
    monkeypatch.setattr(dsh_web, '_current_folder_file_scope', AsyncMock(return_value=scope))
    monkeypatch.setattr(dsh_web, '_prepare_execution_workspace', AsyncMock(return_value=scope.root if shared else context.workspace_root))
    monkeypatch.setattr(dsh_web, '_resolve_terminal_target', AsyncMock(return_value=_executor_target()))
    root = scope.root if shared else context.workspace_root
    terminal = AsyncMock(return_value=(200, json.dumps({'matches': [
        {'path': 'docs/notes.md', 'type': 'file'},
        {'path': '.dsh/private.md', 'type': 'file'},
        {'path': '../foreign/notes.md', 'type': 'file'},
        {'path': context.workspace_root + '/history-only.md', 'type': 'file'},
    ], 'truncated': True, 'incomplete': True}).encode()))
    monkeypatch.setattr(dsh_web, '_terminal_http', terminal)
    query = {'query': ' notes ', 'excludedPaths': ['build[old]'], 'includeHidden': True, 'respectGitignore': False}
    request = _rpc_request('workspaceFiles/search', {'workspaceFileScopeId': 'dsh-a', 'request': query})
    response = await dsh_web._proxy_http(request, 'api/workspaceFiles/search', _user(), context=context)
    value = _result(response)['value']
    prefix = '.folder-files/' if shared else ''
    expected = [{'path': prefix + 'docs/notes.md', 'type': 'file'}]
    if not shared:
        expected.append({'path': 'history-only.md', 'type': 'file'})
    assert value == {'matches': expected, 'truncated': True, 'incomplete': True}
    terminal.assert_awaited_once()
    assert terminal.await_args.args[1:3] == ('GET', 'files/search')
    sent = terminal.await_args.kwargs['query']
    assert sent['path'] == root
    assert sent['query'] == 'notes' and sent['workspace'] == 'true'
    assert sent['show_hidden'] == 'true' and sent['respect_gitignore'] == 'false'
    assert json.loads(sent['excluded_paths']) == ['build[old]', *sorted(dsh_web.PRIVATE_WORKSPACE_DIRECTORIES)]


@pytest.mark.asyncio
async def test_workspace_search_refuses_a_foreign_session_before_executor_discovery(monkeypatch):
    terminal = AsyncMock()
    monkeypatch.setattr(dsh_web, '_resolve_terminal_target', terminal)
    response = await dsh_web._proxy_http(_rpc_request('workspaceFiles/search', {
        'workspaceFileScopeId': 'foreign', 'request': {
            'query': 'secret', 'excludedPaths': [], 'includeHidden': True, 'respectGitignore': False,
        }}), 'api/workspaceFiles/search', _user(), context=_context())
    assert _result(response)['error']['code'] == 'session-not-found'
    terminal.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [
    {'query': ' '}, {'includeHidden': 1}, {'respectGitignore': None},
    {'excludedPaths': ['valid', 1]}, {'path': '/foreign'},
])
async def test_workspace_search_validates_native_preferences_before_executor_discovery(monkeypatch, change):
    terminal = AsyncMock()
    monkeypatch.setattr(dsh_web, '_resolve_terminal_target', terminal)
    query = {'query': 'notes', 'excludedPaths': [], 'includeHidden': False, 'respectGitignore': True, **change}
    response = await dsh_web._proxy_http(_rpc_request('workspaceFiles/search', {
        'workspaceFileScopeId': 'dsh-a', 'request': query,
    }), 'api/workspaceFiles/search', _user(), context=_context())
    assert _result(response)['error']['code'] == 'gateway/bad-request'
    terminal.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelled_workspace_search_closes_executor_request(monkeypatch):
    monkeypatch.setattr(dsh_web, '_resolve_terminal_target', AsyncMock(return_value=_executor_target()))
    cancelled = asyncio.Event()

    async def search(*_a, **_kw):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(dsh_web, '_terminal_http', search)
    request = _rpc_request('workspaceFiles/search', {'workspaceFileScopeId': 'dsh-a', 'request': {
        'query': 'notes', 'excludedPaths': [], 'includeHidden': False, 'respectGitignore': True,
    }})
    request.is_disconnected = AsyncMock(return_value=True)
    response = await asyncio.wait_for(dsh_web._proxy_http(request, 'api/workspaceFiles/search', _user(), context=_context()), 1)
    assert response.status_code == 499
    assert cancelled.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("result_kind", ["directory", "file", "escape"])
async def test_directory_selection_resolves_inside_the_authenticated_executor(
    monkeypatch, result_kind
):
    context = _context()
    root = context.workspace_root
    target = dsh_web.DshProxyTarget(
        base_url="http://executor.test/agent",
        headers={"Authorization": "Bearer test-route-key"},
        connection={},
        policy_id="test",
        context_id="default",
        direct=True,
    )
    monkeypatch.setattr(
        dsh_web, "_resolve_terminal_target", AsyncMock(return_value=target)
    )
    calls = []

    async def terminal(scoped, method, path, terminal_id, *, payload):
        calls.append(payload)
        assert scoped.base_url == target.base_url
        assert scoped.headers["Authorization"] != target.headers["Authorization"]
        assert method == "POST" and path == "executor/v1/fs"
        if payload["action"] == "resolve":
            if result_kind == "escape":
                return 403, b'{"detail":"path escapes the executor workspace"}'
            return 200, json.dumps({"targetKey": root + "/src"}).encode()
        return 200, json.dumps({"info": {"type": result_kind}}).encode()

    monkeypatch.setattr(dsh_web, "_terminal_http", terminal)
    if result_kind == "directory":
        assert (
            await dsh_web._resolve_workspace_directory(
                SimpleNamespace(), _user(), context, root + "/src"
            )
            == root + "/src"
        )
        assert calls == [
            {"action": "resolve", "path": root + "/src"},
            {"action": "stat", "target": root + "/src"},
        ]
    else:
        with pytest.raises(HTTPException) as error:
            await dsh_web._resolve_workspace_directory(
                SimpleNamespace(), _user(), context, root + "/src"
            )
        assert error.value.status_code == (403 if result_kind == "escape" else 404)


@pytest.mark.asyncio
async def test_subdirectory_upload_keeps_project_accounting_and_relative_model_reference(
    monkeypatch,
):
    context = _context()
    context.session.project_id = 7
    context.session.context_state = {
        "workspace_root": "/home/user/workspace/.projects/7/src"
    }
    monkeypatch.setattr(
        dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context)
    )
    monkeypatch.setattr(
        dsh_web.Projects, "get_project_by_id", lambda *_args: SimpleNamespace(id=7)
    )
    upload = AsyncMock(return_value={"path": "src/assets/page.html", "size": 5})
    monkeypatch.setattr(dsh_web, "upload_to_workspace", upload)

    result = await dsh_web.upload_dsh_chat_workspace_file(
        _upload_request(context.workspace_root + "/assets", b"multipart"),
        context.chat_id,
        _user(),
    )

    assert upload.call_args.args[2] == "src/assets"
    assert upload.call_args.args[3].root == "/home/user/workspace/.projects/7"
    assert result["path"] == "assets/page.html"


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["write", "rename", "trash"])
async def test_subdirectory_file_changes_use_project_relative_storage_paths(
    monkeypatch, action
):
    context = _context()
    context.session.project_id = 7
    context.session.context_state = {
        "workspace_root": "/home/user/workspace/.projects/7/src"
    }
    monkeypatch.setattr(
        dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context)
    )
    monkeypatch.setattr(
        dsh_web, "_resolve_terminal_target", AsyncMock(return_value=_executor_target())
    )
    monkeypatch.setattr(dsh_web, "_terminal_http", AsyncMock(return_value=(200, b"{}")))
    ledger = MagicMock()
    monkeypatch.setattr(dsh_web, "StorageLedger", ledger)
    relocate = Mock()
    monkeypatch.setattr(agent_files, "move_file_locations", relocate)
    request = _json_request(
        {
            "path": "page.html",
            "content": "hello",
            "action": action,
            "name": "renamed.html",
        }
    )
    if action == "write":
        await dsh_web.write_dsh_chat_workspace_file(request, context.chat_id, _user())
        assert ledger.observe_file.call_args.kwargs["path"] == "src/page.html"
    else:
        await dsh_web.change_dsh_chat_workspace_entry(request, context.chat_id, _user())
        if action == "rename":
            assert ledger.move_prefix.call_args.kwargs["source"] == "src/page.html"
            assert (
                ledger.move_prefix.call_args.kwargs["destination"] == "src/renamed.html"
            )
            relocate.assert_called_once_with(
                "user-a", "/home/user/workspace/.projects/7/src", "page.html",
                "/home/user/workspace/.projects/7/src", "renamed.html",
            )
        else:
            assert (
                ledger.mark_deleted_prefix.call_args.kwargs["path"] == "src/page.html"
            )
            relocate.assert_not_called()


def _rpc_request(method: str, payload: dict, rpc_id: str = "rpc-a"):
    body = json.dumps(
        {
            "type": "client-request",
            "rpcId": rpc_id,
            "method": method,
            "payload": {"args": payload} if method.startswith(("directoryPicker/", "workspaceFiles/")) else payload,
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
@pytest.mark.parametrize(
    "path", ["../../other/private.pdf", "/tmp/outside.pdf", "", "bad\x00.pdf"]
)
async def test_workspace_download_rejects_paths_before_contacting_executor(
    monkeypatch, path
):
    context = _context()
    monkeypatch.setattr(
        dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context)
    )
    target = AsyncMock()
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", target)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": urlencode({"path": path}).encode(),
        }
    )
    with pytest.raises(HTTPException) as error:
        await dsh_web.download_dsh_chat_workspace_file(
            request, context.chat_id, _user()
        )
    assert error.value.status_code == 400
    target.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "encoded_filename"),
    [
        ("report #1.pdf", "report%20%231.pdf"),
        ("\u53d1\u7968.pdf", "%E5%8F%91%E7%A5%A8.pdf"),
        (" report.pdf ", "%20report.pdf%20"),
    ],
)
async def test_workspace_download_streams_original_bytes_and_releases_executor(
    monkeypatch, filename, encoded_filename
):
    context = _context()
    context.session.context_state = {
        "workspace_root": "/home/user/workspace/.projects/7/src"
    }
    resolve = AsyncMock(return_value=context)
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    monkeypatch.setattr(
        dsh_web, "_resolve_terminal_target", AsyncMock(return_value=_executor_target())
    )
    chunks = [b"original\x00", b"\xff\xfebinary"]

    async def content():
        for chunk in chunks:
            yield chunk

    upstream = MagicMock(status=200)
    upstream.content.iter_chunked.return_value = content()
    session = SimpleNamespace(request=AsyncMock(return_value=upstream))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=session))
    path = context.workspace_root + "/" + filename
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": urlencode({"path": path, "root": "/", "cwd": "/"}).encode(),
            "headers": [],
        }
    )
    user = _user()
    response = await dsh_web.download_dsh_chat_workspace_file(
        request, context.chat_id, user
    )
    resolve.assert_awaited_once_with(request, user, context.chat_id)
    body = []

    async def send(message):
        if message["type"] == "http.response.body":
            body.append(message["body"])

    await response({"type": "http", "asgi": {"spec_version": "2.4"}}, AsyncMock(), send)
    assert b"".join(body) == b"".join(chunks)
    assert (
        response.headers["content-disposition"]
        == "attachment; filename*=UTF-8''" + encoded_filename
    )
    assert response.headers["cache-control"] == "private, no-store"
    assert session.request.call_args.args[0] == "GET"
    upstream_url = urlsplit(session.request.call_args.args[1])
    assert upstream_url.path == "/files/download"
    assert parse_qs(upstream_url.query) == {
        "path": [path],
        "root": [context.workspace_root],
    }
    assert (
        session.request.call_args.kwargs["headers"]["Authorization"] == "Bearer route-key"
    )
    upstream.release.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["send", "read", "cancel"])
async def test_workspace_download_releases_executor_when_streaming_is_interrupted(
    failure,
):
    async def content():
        if failure == "read":
            raise dsh_web.aiohttp.ClientPayloadError("upstream disconnected")
        yield b"original bytes"

    upstream = MagicMock(status=200)
    upstream.content.iter_chunked.return_value = content()
    response = dsh_web._WorkspaceDownloadResponse(upstream, "report.pdf")

    async def send(message):
        if message["type"] == "http.response.body":
            if failure == "cancel":
                raise asyncio.CancelledError()
            raise BrokenPipeError("client disconnected")

    expected = {
        "send": ClientDisconnect,
        "read": dsh_web.aiohttp.ClientPayloadError,
        "cancel": asyncio.CancelledError,
    }[failure]
    with pytest.raises(expected):
        await response(
            {"type": "http", "asgi": {"spec_version": "2.4"}}, AsyncMock(), send
        )
    upstream.release.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404, 413, 500])
async def test_failed_workspace_download_releases_response_and_preserves_access_errors(
    monkeypatch, status
):
    context = _context()
    monkeypatch.setattr(
        dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context)
    )
    monkeypatch.setattr(
        dsh_web, "_resolve_terminal_target", AsyncMock(return_value=_executor_target())
    )
    upstream = MagicMock(status=status)
    responses = [MagicMock(status=403), upstream] if status == 403 else [upstream]
    session = SimpleNamespace(request=AsyncMock(side_effect=responses))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=session))
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": b"path=missing.pdf",
            "headers": [],
        }
    )
    with pytest.raises(HTTPException) as error:
        await dsh_web.download_dsh_chat_workspace_file(
            request, context.chat_id, _user()
        )
    assert error.value.status_code == (status if status in (403, 404, 413) else 502)
    for response in responses:
        response.release.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["GET", "HEAD"])
async def test_workspace_download_reconnects_once_before_streaming(monkeypatch, method):
    context, user = _context(), _user()
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    old = _executor_target()
    fresh = dsh_web.replace(old, base_url="http://fresh.test/agent")
    resolve = AsyncMock(side_effect=[old, fresh])
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve)
    session = SimpleNamespace(request=AsyncMock(side_effect=[
        dsh_web.aiohttp.ServerDisconnectedError(), MagicMock(status=206),
    ]))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=session))
    request = Request({"type": "http", "method": method, "path": "/", "query_string": b"path=report.bin",
                       "headers": [(b"range", b"bytes=2-")]})
    response = await dsh_web.download_dsh_chat_workspace_file(request, context.chat_id, user)
    assert response.status_code == 206
    assert resolve.await_args.kwargs["force_refresh"] is True
    assert urlsplit(session.request.await_args.args[1]).hostname == "fresh.test"
    assert session.request.await_args.kwargs["headers"]["Range"] == "bytes=2-"


@pytest.mark.asyncio
@pytest.mark.parametrize("method,status", [("GET", 206), ("GET", 416), ("HEAD", 200)])
async def test_workspace_resume_preserves_range_headers_and_status(monkeypatch, method, status):
    context = _context()
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=_executor_target()))
    upstream = MagicMock(status=status, headers={
        "Accept-Ranges": "bytes", "Content-Range": "bytes 2-5/10", "Content-Length": "4",
        "ETag": '"stable"', "Last-Modified": "Tue, 15 Sep 2026 06:00:00 GMT",
    })
    session = SimpleNamespace(request=AsyncMock(return_value=upstream))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=session))
    request = Request({"type": "http", "method": method, "path": "/", "query_string": b"path=report.bin",
                       "headers": [(b"range", b"bytes=2-5"), (b"if-range", b'"stable"'), (b"authorization", b"untrusted")]})
    response = await dsh_web.download_dsh_chat_workspace_file(request, context.chat_id, _user())
    assert response.status_code == status
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert response.headers["content-length"] == "4"
    assert response.headers["etag"] == '"stable"'
    assert session.request.call_args.args[0] == method
    headers = {key.lower(): value for key, value in session.request.call_args.kwargs["headers"].items()}
    assert headers["range"] == "bytes=2-5" and headers["if-range"] == '"stable"'
    assert headers["authorization"] == "Bearer route-key"


@pytest.mark.asyncio
async def test_conditional_workspace_upload_returns_its_saved_etag(monkeypatch):
    context = _context()
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    uploaded = {"path": "report.xlsx", "size": 16, "etag": '"saved-version"'}
    save = AsyncMock(return_value=uploaded)
    monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", save)
    request = Request({"type": "http", "method": "POST", "path": "/", "query_string": b"",
        "headers": [(b"if-match", b'"opened-version"')]})
    response = await dsh_web.upload_dsh_chat_workspace_file(request, context.chat_id, _user())
    assert response.headers["etag"] == '"saved-version"'
    assert json.loads(response.body) == uploaded
    assert save.call_args.args[0].headers["if-match"] == '"opened-version"'


@pytest.mark.asyncio
@pytest.mark.parametrize("method,status", [("HEAD", 200), ("GET", 206), ("GET", 416)])
async def test_pdf_preview_reuses_bounded_workspace_stream_and_keeps_ranges(monkeypatch, method, status):
    context = _context()
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=_executor_target()))
    upstream = MagicMock(status=status, headers={
        "Content-Type": "application/octet-stream", "Content-Length": "4",
        "Content-Range": "bytes 2-5/10", "Accept-Ranges": "bytes", "ETag": '"same-file"',
    })
    session = SimpleNamespace(request=AsyncMock(return_value=upstream))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=session))
    request = Request({"type": "http", "method": method, "path": "/", "query_string": b"path=report.pdf&preview=pdf",
                       "headers": [(b"range", b"bytes=2-5")]})
    response = await dsh_web.download_dsh_chat_workspace_file(request, context.chat_id, _user())
    assert response.status_code == status
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert response.headers["etag"] == '"same-file"'
    params = parse_qs(urlsplit(session.request.call_args.args[1]).query)
    assert params == {"path": [context.workspace_root + "/report.pdf"], "root": [context.workspace_root],
                      "max_bytes": [str(dsh_web._WORKSPACE_FILE_MAX_BYTES)]}


@pytest.mark.asyncio
@pytest.mark.parametrize("path,code", [("report.html", 415), ("../../private.pdf", 400)])
async def test_inline_pdf_never_opens_other_formats_or_unscoped_paths(monkeypatch, path, code):
    context = _context()
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    target = AsyncMock(side_effect=AssertionError("Rejected preview must not open an executor"))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", target)
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [],
                       "query_string": urlencode({"path": path, "preview": "pdf"}).encode()})
    with pytest.raises(HTTPException) as error:
        await dsh_web.download_dsh_chat_workspace_file(request, context.chat_id, _user())
    assert error.value.status_code == code
    target.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"action": []},
        {"action": "purge", "path": "report.txt"},
        {"action": "trash", "path": "."},
        {"action": "trash", "path": "../../other/report.txt"},
        {"action": "rename", "path": "report.txt", "name": "../outside"},
    ],
)
async def test_workspace_entry_rejects_invalid_mutations_before_executor(
    monkeypatch, payload
):
    context = _context()

    async def resolve(*_args):
        return context

    async def reject(*_args, **_kwargs):
        raise AssertionError("Invalid entry must not reach an executor")

    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", reject)
    with pytest.raises(HTTPException) as error:
        await dsh_web.change_dsh_chat_workspace_entry(
            _json_request(payload), context.chat_id, _user()
        )
    assert error.value.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["rename", "trash"])
async def test_workspace_entry_uses_authorized_executor_and_server_root(
    monkeypatch, action
):
    context = _context()
    calls = []

    async def resolve(*_args):
        return context

    async def target(*_args, **_kwargs):
        return _executor_target()

    async def terminal(resolved, method, path, session_id, *, payload):
        calls.append((resolved, method, path, session_id, payload))
        return (
            200,
            json.dumps(
                {"path": payload.get("path"), "destination": payload.get("destination")}
            ).encode(),
        )

    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", target)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal)
    relocate = Mock()
    monkeypatch.setattr(agent_files, "move_file_locations", relocate)
    result = await dsh_web.change_dsh_chat_workspace_entry(
        _json_request(
            {
                "path": "report.txt",
                "action": action,
                "name": "result.txt",
                "workspace_root": "/other",
            }
        ),
        context.chat_id,
        _user(),
    )
    assert result["action"] == action
    _, method, path, terminal_id, payload = calls[0]
    assert method == "POST"
    assert path == ("files/move" if action == "rename" else "files/trash")
    assert payload["workspace_root"] == context.workspace_root
    assert terminal_id == dsh_web._terminal_session_id(
        "user-a", context.chat_id, context.workspace_root
    )
    assert (
        payload.get("source", payload.get("path"))
        == context.workspace_root + "/report.txt"
    )
    if action == "rename":
        relocate.assert_called_once_with(
            "user-a", context.workspace_root, "report.txt",
            context.workspace_root, "result.txt",
        )
    else:
        relocate.assert_not_called()


@pytest.mark.asyncio
async def test_failed_workspace_rename_keeps_attachment_locations(monkeypatch):
    context = _context()
    relocate = Mock()
    monkeypatch.setattr(agent_files, "move_file_locations", relocate)
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=_executor_target()))
    monkeypatch.setattr(dsh_web, "_terminal_http", AsyncMock(return_value=(409, b'{"detail":"File already exists"}')))
    with pytest.raises(HTTPException) as error:
        await dsh_web.change_dsh_chat_workspace_entry(
            _json_request({"path": "report.txt", "action": "rename", "name": "result.txt"}),
            context.chat_id, _user(),
        )
    assert error.value.status_code == 409
    relocate.assert_not_called()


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


@pytest.mark.parametrize("method", ["fileReferences/list", "sessionReferenceResolver/candidates"])
def test_reference_discovery_rejects_other_chats(method):
    allowed = {
        "type": "client-request", "rpcId": "references", "method": method,
        "payload": {"args": {"agentId": "dsh-a", "query": "report"}},
    }
    assert dsh_web._validate_scoped_rpc_envelope(_context(), allowed, _user()) is None
    denied = {**allowed, "payload": {"args": {"agentId": "someone-else", "query": "report"}}}
    response = dsh_web._validate_scoped_rpc_envelope(_context(), denied, _user())
    assert _result(response)["error"]["code"] == "session-not-found"


@pytest.mark.asyncio
@pytest.mark.parametrize("malformed", [False, True])
async def test_session_candidates_never_scan_shared_worker_history(monkeypatch, malformed):
    envelope = {
        "type": "client-request", "rpcId": "references", "method": "sessionReferenceResolver/candidates",
        "payload": {"args": {"agentId": "dsh-a", "query": "report"}},
    }
    request = _rpc_request(envelope["method"], envelope["payload"], envelope["rpcId"])
    if malformed:
        request.body = AsyncMock(return_value=b"broken")
    target = AsyncMock(side_effect=AssertionError("reference discovery must not contact a shared worker"))
    monkeypatch.setattr(dsh_web, "_resolve_target", target)
    if malformed:
        with pytest.raises(HTTPException) as error:
            await dsh_web._proxy_http(request, "api/sessionReferenceResolver/candidates", _user(), context=_context())
        assert error.value.status_code == 403
    else:
        response = await dsh_web._proxy_http(request, "api/sessionReferenceResolver/candidates", _user(), context=_context())
        assert _result(response) == {"ok": True, "value": []}
    target.assert_not_awaited()


def _file_reference_request(query, agent_id="dsh-a"):
    request = _rpc_request("fileReferences/list", {"args": {"agentId": agent_id, "query": query}})

    async def receive():
        await asyncio.Event().wait()

    request.receive = receive
    return request


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["notes", "", "docs/no"])
async def test_file_references_use_bound_executor_and_native_candidate_contract(monkeypatch, query):
    context = _context()
    context.session.context_state = {"workspace_root": "/home/user/workspace/.projects/7"}
    root = context.workspace_root
    target = SimpleNamespace(direct=False, base_url="http://executor.test", context_id=context.terminal_context_id)
    resolve = AsyncMock(return_value=target)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve)
    worker = AsyncMock(side_effect=AssertionError("file references must not use Worker FS"))
    monkeypatch.setattr(dsh_web, "_resolve_target", worker)
    list_directory = query != "notes"
    parent = root + "/docs" if query == "docs/no" else root
    entries = [
        {"path": parent + "/notes.txt", "name": "notes.txt", "type": "file"},
        {"path": parent + "/notes.txt", "name": "notes.txt", "type": "file"},
        {"path": parent + "/notes", "name": "notes", "type": "directory"},
        {"path": "/outside/leak.txt", "name": "../leak.txt", "type": "file"},
        {"path": root + "/.wangh-runtime/secret", "name": ".wangh-runtime", "type": "directory"},
        {"path": root + "/.hidden", "name": ".hidden", "type": "file"},
    ]
    upstream = AsyncMock(return_value=(200, json.dumps({"entries" if list_directory else "results": entries}).encode()))
    monkeypatch.setattr(dsh_web, "_terminal_http", upstream)
    result = await dsh_web._proxy_http(_file_reference_request(query), "api/fileReferences/list", _user(), context=context)
    candidates = _result(result)["value"]
    prefix = "docs/" if query == "docs/no" else ""
    assert sorted(candidates, key=lambda item: item["path"]) == [
        {"path": prefix + "notes", "kind": "directory"},
        {"path": prefix + "notes.txt", "kind": "file"},
    ]
    assert upstream.call_args.args[:3] == (target, "GET", "files/list" if list_directory else "files/search")
    assert upstream.call_args.kwargs["query"]["directory" if list_directory else "path"] == parent
    assert resolve.await_count == 1
    assert resolve.call_args.kwargs == {"context_id": context.terminal_context_id}
    worker.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("query,agent_id", [("../../", "dsh-a"), ("/etc/", "dsh-a"), (None, "dsh-a"), ("x\x00", "dsh-a"), ("notes", "other-chat")])
async def test_file_reference_invalid_scope_never_contacts_executor(monkeypatch, query, agent_id):
    resolve = AsyncMock(side_effect=AssertionError("invalid scope must not provision an executor"))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve)
    response = await dsh_web._proxy_http(_file_reference_request(query, agent_id), "api/fileReferences/list", _user(), context=_context())
    result = _result(response)
    assert not result["ok"] or result["value"] == []
    resolve.assert_not_awaited()


@pytest.mark.asyncio
async def test_file_reference_limit_and_disconnect_cancel_upstream(monkeypatch):
    context = _context()
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=SimpleNamespace(direct=False)))
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def upstream(*args, **kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(dsh_web, "_terminal_http", upstream)
    request = _file_reference_request("notes")

    async def receive():
        await started.wait()
        return {"type": "http.disconnect"}

    request.receive = receive
    result = await dsh_web._proxy_http(request, "api/fileReferences/list", _user(), context=context)
    assert result.status_code == 499
    assert cancelled.is_set()
    monkeypatch.setattr(dsh_web, "_terminal_http", AsyncMock(return_value=(200, json.dumps({"results": [
        {"path": context.workspace_root + f"/notes-{index}.txt", "type": "file"} for index in range(30)
    ]}).encode())))
    result = await dsh_web._proxy_http(_file_reference_request("notes"), "api/fileReferences/list", _user(), context=context)
    assert len(_result(result)["value"]) == 20


@pytest.mark.asyncio
async def test_unscoped_session_candidates_are_rejected():
    with pytest.raises(HTTPException) as error:
        await dsh_web._proxy_http(_rpc_request("sessionReferenceResolver/candidates", {"args": {"agentId": "dsh-a", "query": ""}}), "api/sessionReferenceResolver/candidates", _user())
    assert error.value.status_code == 403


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
    raw_entries = [{"name": ".wangh-runtime", "type": "directory"}] + [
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
            _rpc_request("directoryPicker/list", {}),
            "api/directoryPicker/list",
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
            _rpc_request("directoryPicker/list", {}),
            "api/directoryPicker/list",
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
            _rpc_request("directoryPicker/list", {}),
            "api/directoryPicker/list",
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
                "directoryPicker/createDirectory",
                {"path": ".", "name": "notes"},
            ),
            "api/directoryPicker/createDirectory",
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


@pytest.mark.asyncio
async def test_read_file_returns_a_bounded_native_page_from_executor(monkeypatch):
    context = _context()
    path = f"{context.workspace_root}/notes/readme.md"
    async def chunks(_size):
        yield b"# Executor file\n"
    source = SimpleNamespace(status=200, headers={"content-length": "16", "etag": '\"source\"'},
        content=SimpleNamespace(iter_chunked=chunks), release=MagicMock())
    opening = AsyncMock(return_value=source)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opening)
    response = await dsh_web._proxy_http(
        _rpc_request("workspaceFiles/read", {"workspaceFileScopeId": "dsh-a", "path": "notes/readme.md", "range": {}}),
        "api/workspaceFiles/read", _user(), context=context)
    assert _result(response) == {"ok": True, "value": {
        "absolutePath": path, "version": '\"source\"', "bytes": 16,
        "offset": 1, "text": "# Executor file\n", "lines": 2, "eof": True}}
    assert opening.await_args.args[3] == path
    source.release.assert_called_once()


@pytest.mark.asyncio
async def test_read_file_can_follow_a_previous_conversation_root_read_only(monkeypatch):
    context = _context()
    previous = "/home/user/workspace/.wangh/chats/previous"
    scope = agent_files.WorkspaceScope(
        "user-a", None, None, "/home/user/workspace/.folders/selected", "folder",
        history_roots=(previous,),
    )
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", AsyncMock(return_value=scope.root))
    monkeypatch.setattr(agent_files, "resolve_imported_workspace_path", AsyncMock(side_effect=lambda _request, _user, _scope, path: path))
    content = b"old conversation file\n"

    async def chunks(_size):
        yield content

    source = SimpleNamespace(
        status=200,
        headers={"content-length": str(len(content)), "etag": '"history"'},
        content=SimpleNamespace(iter_chunked=chunks),
        release=Mock(),
    )
    opening = AsyncMock(return_value=source)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opening)
    body = json.dumps({
        "type": "client-request", "rpcId": "rpc-a", "method": "workspaceFiles/read",
        "payload": {"args": {"workspaceFileScopeId": "dsh-a", "path": previous + "/notes.txt", "range": {}}},
    }).encode()

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    request = Request({"type": "http", "method": "POST", "path": "/",
        "query_string": b"", "headers": [(b"content-type", b"application/json")]}, receive)
    response = await dsh_web._proxy_http(
        request,
        "api/workspaceFiles/read", _user(), context=context,
    )

    result = _result(response)
    assert result["ok"] is True
    assert result["value"]["text"] == content.decode()
    assert result["value"]["absolutePath"] == previous + "/notes.txt"
    assert opening.await_args.kwargs["workspace_root"] == previous
    source.release.assert_called_once()


@pytest.mark.asyncio
async def test_shared_folder_file_content_reads_through_workspace_rpc(monkeypatch):
    context = _context()
    folder_root = "/home/user/workspace/.folders/selected"
    context.session.context_state.update({"workspace_root": folder_root, "workspace_folder_id": "folder-a"})
    scope = agent_files.WorkspaceScope("user-a", None, "folder-a", folder_root, "folder",
        history_roots=(context.workspace_root,))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", AsyncMock(return_value=folder_root))
    content = b"Shared folder paper notes\n"

    async def chunks(_size):
        yield content

    source = SimpleNamespace(status=200, headers={"content-length": str(len(content)), "etag": '"shared"'},
        content=SimpleNamespace(iter_chunked=chunks), release=Mock())
    opening = AsyncMock(return_value=source)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opening)
    response = await dsh_web._proxy_http(
        _rpc_request("workspaceFiles/read", {"workspaceFileScopeId": "dsh-a", "path": "paper/notes.md", "range": {}}),
        "api/workspaceFiles/read", _user(), context=context)

    value = _result(response)["value"]
    assert value["text"] == content.decode()
    assert value["absolutePath"] == f"{folder_root}/paper/notes.md"
    assert opening.await_args.args[3] == value["absolutePath"]
    assert opening.await_args.kwargs["workspace_root"] == folder_root
    source.release.assert_called_once()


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
        if path == "files/download":
            return 200, b"original text"
        return 200, json.dumps({"path": payload["path"], "size": 11}).encode()

    observed = []
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve_context)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_terminal)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)
    monkeypatch.setattr(
        dsh_web.StorageLedger, "observe_file", lambda **kwargs: observed.append(kwargs)
    )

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
            "GET",
            "files/download",
            dsh_web._terminal_session_id("user-a", context.chat_id, context.workspace_root),
            None,
            {"path": path, "root": context.workspace_root, "max_bytes": str(dsh_web._WORKSPACE_FILE_MAX_BYTES)},
            dsh_web._WORKSPACE_FILE_MAX_BYTES,
        ),
        (
            "POST",
            "files/write",
            dsh_web._terminal_session_id(
                "user-a", context.chat_id, context.workspace_root
            ),
            {"path": path, "content": "hello world"},
            None,
            None,
        )
    ]
    assert observed == []


def test_chat_workspace_write_rejects_a_path_outside_the_binding(monkeypatch):
    context = _context()
    monkeypatch.setattr(
        dsh_web,
        "_resolve_scoped_surface_context",
        lambda *_args: asyncio.sleep(0, result=context),
    )
    monkeypatch.setattr(
        dsh_web,
        "_resolve_terminal_target",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("must not resolve executor")
        ),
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
            "directoryPicker/list",
            {"path": "/etc"},
            "directory-outside-workspace",
        ),
        (
            "directoryPicker/createDirectory",
            {"path": "/etc", "name": "notes"},
            "directory-outside-workspace",
        ),
        (
            "workspaceFiles/read",
            {"workspaceFileScopeId": "dsh-a", "path": "/etc", "range": {}},
            "workspace-file/outside-workspace",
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
    assert result["error"]["details"] == ({"path": "/etc"} if method == "workspaceFiles/read" else {"sessionId": "dsh-a", "path": "/etc"})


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


@pytest.mark.asyncio
async def test_nested_directory_creation_records_the_owned_project_and_invalidates_listing(monkeypatch):
    context = _context()
    request = SimpleNamespace(json=AsyncMock(return_value={"path": ".", "name": "docs/drafts"}))
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=_executor_target()))
    upstream = AsyncMock(return_value=(200, b"{}"))
    monkeypatch.setattr(dsh_web, "_terminal_http", upstream)
    scope = SimpleNamespace(project_id="project-a", user_id="user-a", storage_id="storage-a",
        relative_path=lambda path: path.removeprefix(context.workspace_root + "/"),
        ledger_path=lambda path: "chat-a/" + path)
    monkeypatch.setattr(dsh_web, "_dsh_file_scope", lambda owner, chat: scope)
    record, invalidate = MagicMock(), MagicMock()
    monkeypatch.setattr(dsh_web.StorageLedger, "record_file", record)
    monkeypatch.setattr(dsh_web, "_invalidate_workspace_listing", invalidate)
    result = await dsh_web.dsh_workspace_mkdir(request, "chat-a", _user())
    assert result == {"path": context.workspace_root + "/docs/drafts"}
    assert upstream.await_args.kwargs["payload"] == result
    assert record.call_args.kwargs == {"user_id": "user-a", "workspace_id": "storage-a",
        "path": "chat-a/docs/drafts", "size_bytes": 0, "object_type": "directory",
        "metadata": {"source": "web.mkdir"}}
    invalidate.assert_called_once_with(_user(), context)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["../outside", "/outside", "docs/../../outside", "docs//drafts"])
async def test_nested_directory_creation_rejects_escaping_or_empty_segments_before_provisioning(monkeypatch, name):
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=_context()))
    target = AsyncMock()
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", target)
    with pytest.raises(HTTPException) as error:
        await dsh_web.dsh_workspace_mkdir(SimpleNamespace(json=AsyncMock(return_value={"path": ".", "name": name})), "chat-a", _user())
    assert error.value.status_code == 400
    target.assert_not_awaited()


def _watch_fixture(context):
    streams = SimpleNamespace(streams={"watch-a": {}}, close_stream=MagicMock())
    websocket = SimpleNamespace(send_json=AsyncMock())
    frame = {"streamId": "watch-a", "payload": {"args": {
        "workspaceFileScopeId": context.harness_session_id,
        "path": context.workspace_root + "/watched",
    }}}
    return streams, websocket, frame


def _watch_timeout_ticks(monkeypatch, streams, count):
    intervals = []

    async def tick(awaitable, *, timeout):
        awaitable.close()
        intervals.append(timeout)
        if len(intervals) == count:
            streams.streams.clear()
        raise asyncio.TimeoutError()

    monkeypatch.setattr(dsh_web.asyncio, "wait_for", tick)
    return intervals


@pytest.mark.asyncio
async def test_workspace_watch_file_reuses_stat_and_detects_type_and_absence_changes(monkeypatch):
    context = _context()
    streams, websocket, frame = _watch_fixture(context)
    intervals = _watch_timeout_ticks(monkeypatch, streams, 8)
    outcomes = [
        ("list", None), ("stat", {"version": "v1"}),
        ("stat", {"version": "v2"}),
        ("stat", None),
        ("stat", None),
        ("stat", "directory"), ("list", {"entries": []}),
        ("list", None), ("stat", {"version": "v3"}),
        ("stat", {"version": "v3"}),
        ("stat", {"version": "v3"}),
    ]
    calls = []

    async def read(_request, _user, _context, envelope, **kwargs):
        method, value = outcomes[len(calls)]
        calls.append(envelope["method"])
        assert envelope["method"] == "workspaceFiles." + method
        if value is None:
            return dsh_web._rpc_error("watch-a", code="workspace-file/not-found", message="gone")
        if value == "directory":
            return dsh_web._rpc_error("watch-a", code="workspace-file/not-regular-file", message="directory")
        return dsh_web._rpc_ok("watch-a", value)

    monkeypatch.setattr(dsh_web, "_proxy_workspace_resource", read)
    await dsh_web._watch_executor_workspace(websocket, _user(), context, streams, frame)
    assert len(calls) == len(outcomes)
    # A missing file is probed once per tick; unchanged files back off like directories.
    assert intervals == [1.5, 1.5, 1.5, 3.0, 1.5, 1.5, 3.0, 6.0]
    values = [call.args[0]["value"] for call in websocket.send_json.call_args_list]
    assert [value["kind"] for value in values] == ["ready"] + ["change"] * 4
    assert values[1]["change"]["version"] == "v2"
    assert values[2]["change"]["absent"] is True
    assert values[4]["change"]["version"] == "v3"
    assert not dsh_web._workspace_listing_cache.observers


@pytest.mark.asyncio
async def test_workspace_watch_directory_backoff_is_bounded_and_resets_on_change(monkeypatch):
    context = _context()
    streams, websocket, frame = _watch_fixture(context)
    intervals = _watch_timeout_ticks(monkeypatch, streams, 6)
    read = AsyncMock(side_effect=[
        dsh_web._rpc_ok("watch-a", {"entries": entries})
        for entries in [[], [], [], [], [{"name": "new"}], [{"name": "new"}]]
    ])
    monkeypatch.setattr(dsh_web, "_proxy_workspace_resource", read)
    await dsh_web._watch_executor_workspace(websocket, _user(), context, streams, frame)
    assert intervals == [1.5, 3.0, 6.0, 6.0, 1.5, 3.0]
    assert read.await_count == 6
    assert all(call.args[3]["method"] == "workspaceFiles.list" for call in read.call_args_list)
    assert [call.args[0]["value"]["kind"] for call in websocket.send_json.call_args_list] == ["ready", "change"]


@pytest.mark.asyncio
async def test_passive_workspace_poll_uses_existing_route_without_preparing_or_touching(monkeypatch):
    context = _context()
    scope = SimpleNamespace(root=context.workspace_root)
    resource = SimpleNamespace(path=context.workspace_root, view_path=".folder-files", scope=scope)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    monkeypatch.setattr(dsh_web, "_folder_resource_path", Mock(return_value=resource))
    prepare = AsyncMock(side_effect=AssertionError("passive reads cannot prepare a workspace"))
    monkeypatch.setattr(dsh_web, "_resolved_folder_resource_path", prepare)
    monkeypatch.setattr(dsh_web, "get_agent_terminal_connection", Mock(return_value={"config": {}}))
    monkeypatch.setattr(dsh_web, "existing_agent_runtime_route", AsyncMock(return_value=("http://existing", "key")))
    ensure = AsyncMock(side_effect=AssertionError("passive reads cannot ensure a runtime"))
    monkeypatch.setattr(dsh_web, "ensure_agent_runtime", ensure)
    upstream = AsyncMock(return_value=(200, b'{"entries":[{"name":"notes.md","type":"file","size":12}]}'))
    monkeypatch.setattr(dsh_web, "_terminal_http", upstream)
    monkeypatch.setattr(dsh_web, "_stored_file_sources", Mock(return_value={}))
    shared_list = AsyncMock(side_effect=AssertionError("shared-folder proxy provisions"))
    monkeypatch.setattr(dsh_web, "list_workspace_directory", shared_list)

    result = _result(await dsh_web._proxy_workspace_resource(SimpleNamespace(), _user(), context, {
        "rpcId": "watch", "method": "workspaceFiles.list", "payload": {"path": context.workspace_root},
    }, polling=True))

    assert result["ok"] and result["value"]["entries"] == [{"name": "notes.md", "type": "file",
        "size": 12, "path": ".folder-files/notes.md", "absolute_path": context.workspace_root + "/notes.md"}]
    assert upstream.await_args.args[0].base_url == "http://existing/agent"
    ensure.assert_not_awaited()
    prepare.assert_not_awaited()
    shared_list.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("initially_idle", [False, True])
async def test_workspace_watch_waits_quietly_for_idle_executor_and_recovers(monkeypatch, initially_idle):
    context = _context()
    streams, websocket, frame = _watch_fixture(context)
    intervals = _watch_timeout_ticks(monkeypatch, streams, 4)
    read = AsyncMock(side_effect=[
        *([dsh_web._WorkspaceExecutorIdle()] if initially_idle else [dsh_web._rpc_ok("watch-a", {"entries": []})]),
        dsh_web._WorkspaceExecutorIdle(),
        dsh_web._rpc_ok("watch-a", {"entries": [{"name": "new"}]}),
        dsh_web._rpc_ok("watch-a", {"entries": [{"name": "new"}]}),
    ])
    monkeypatch.setattr(dsh_web, "_proxy_workspace_resource", read)

    await dsh_web._watch_executor_workspace(websocket, _user(), context, streams, frame)

    assert intervals[1] == 6.0
    assert all(call.kwargs == {"polling": True} for call in read.await_args_list)
    frames = [call.args[0] for call in websocket.send_json.await_args_list]
    assert [value["value"]["kind"] for value in frames] == ["ready", "change"]
    streams.close_stream.assert_not_called()


@pytest.mark.asyncio
async def test_passive_route_failure_does_not_reprovision(monkeypatch):
    context = _context()
    target = SimpleNamespace(direct=True, connection={}, policy_id="test", context_id="default")
    ensure = AsyncMock()
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", ensure)
    import aiohttp
    for operation in (AsyncMock(side_effect=aiohttp.ClientConnectionError()),
                      AsyncMock(return_value=(401, b""))):
        with pytest.raises(dsh_web._WorkspaceExecutorIdle):
            await dsh_web._executor_workspace_read_with_route_retry(
                SimpleNamespace(), _user(), context, target, operation, polling=True)
    ensure.assert_not_awaited()


@pytest.mark.asyncio
async def test_passive_listing_never_recreates_a_missing_workspace_root(monkeypatch):
    context = _context()
    upstream = AsyncMock(return_value=(404, b""))
    monkeypatch.setattr(dsh_web, "_terminal_http", upstream)
    assert await dsh_web._uncached_terminal_workspace_listing(
        object(), "terminal", context, context.workspace_root, polling=True
    ) == (404, b"")
    upstream.assert_awaited_once()
    assert upstream.await_args.args[1:3] == ("GET", "files/list")


@pytest.mark.asyncio
async def test_terminal_input_reports_activity_but_resize_and_ack_do_not():
    messages = [
        {"type": "websocket.receive", "text": '{"type":"resize","cols":80,"rows":24}'},
        {"type": "websocket.receive", "text": '{"type":"ack","cursor":1}'},
        {"type": "websocket.receive", "bytes": b""},
        {"type": "websocket.receive", "bytes": b"ls\r"},
        {"type": "websocket.disconnect"},
    ]
    websocket = SimpleNamespace(receive=AsyncMock(side_effect=messages))
    upstream = SimpleNamespace(send_str=AsyncMock(), send_bytes=AsyncMock())
    report = Mock()
    await dsh_web._client_to_upstream(websocket, upstream, input_activity=report)
    report.assert_called_once_with()


@pytest.mark.asyncio
async def test_workspace_watch_invalidation_wakes_idle_wait_and_cancel_removes_observer(monkeypatch):
    context = _context()
    streams, websocket, frame = _watch_fixture(context)
    waiting = asyncio.Queue()
    intervals = []

    async def wait(awaitable, *, timeout):
        intervals.append(timeout)
        if len(intervals) < 3:
            awaitable.close()
            raise asyncio.TimeoutError()
        waiting.put_nowait(timeout)
        await awaitable

    monkeypatch.setattr(dsh_web.asyncio, "wait_for", wait)
    read = AsyncMock(return_value=dsh_web._rpc_ok("watch-a", {"entries": []}))
    monkeypatch.setattr(dsh_web, "_proxy_workspace_resource", read)
    task = asyncio.create_task(dsh_web._watch_executor_workspace(websocket, _user(), context, streams, frame))
    try:
        assert await waiting.get() == 6.0
        dsh_web._invalidate_workspace_listing(_user(), context)
        assert await waiting.get() == 1.5
        assert read.await_count == 4
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not dsh_web._workspace_listing_cache.observers
    assert websocket.send_json.await_count == 1
    streams.close_stream.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["rpc", "exception"])
async def test_workspace_watch_initial_failure_reports_error_without_ready(monkeypatch, failure):
    context = _context()
    streams, websocket, frame = _watch_fixture(context)
    read = AsyncMock(side_effect=RuntimeError("offline")) if failure == "exception" else AsyncMock(
        return_value=dsh_web._rpc_error("watch-a", code="gateway/internal", message="offline"))
    monkeypatch.setattr(dsh_web, "_proxy_workspace_resource", read)
    await dsh_web._watch_executor_workspace(websocket, _user(), context, streams, frame)
    websocket.send_json.assert_awaited_once()
    assert websocket.send_json.call_args.args[0]["type"] == "error"
    streams.close_stream.assert_called_once_with("watch-a")
    assert not dsh_web._workspace_listing_cache.observers


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["ready", "rpc-error", "exception"])
async def test_workspace_watch_cancelled_read_cannot_publish_late_state(monkeypatch, outcome):
    context = _context()
    streams, websocket, frame = _watch_fixture(context)
    entered, release, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def finish_after_cancel(*_args, **_kwargs):
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            await release.wait()
        if outcome == "exception":
            raise RuntimeError("late failure")
        if outcome == "rpc-error":
            return dsh_web._rpc_error("watch-a", code="gateway/internal", message="late failure")
        return dsh_web._rpc_ok("watch-a", {"entries": []})

    read = AsyncMock(side_effect=finish_after_cancel)
    monkeypatch.setattr(dsh_web, "_proxy_workspace_resource", read)
    task = asyncio.create_task(dsh_web._watch_executor_workspace(websocket, _user(), context, streams, frame))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        await asyncio.wait_for(cancelled.wait(), 1)
        release.set()
        await asyncio.wait_for(task, 1)
        read.assert_awaited_once()
        websocket.send_json.assert_not_awaited()
        streams.close_stream.assert_not_called()
        assert not dsh_web._workspace_listing_cache.observers
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("event_type,retained,woken", [
    ("step/end", True, True), ("turn/end", True, True),
    ("workspace/changes", True, True), ("text/delta", True, False),
    ("step/end", False, False),
])
async def test_workspace_watch_tool_completion_wakes_only_authorized_retained_streams(
    monkeypatch, event_type, retained, woken,
):
    context = _context()
    streams = dsh_web.ScopedStreams(lambda sid: sid == context.harness_session_id, context.workspace_root)
    if retained:
        assert streams.admit({"type": "open", "streamId": "follow-a", "endpoint": "session/follow", "payload": {"args": {
            "request": {"address": {"kind": "session", "sessionId": context.harness_session_id}},
        }}})
    wakeup = asyncio.Event()
    namespace = dsh_web._terminal_session_id(str(_user().id), context.chat_id, context.workspace_root)
    dispose = dsh_web._workspace_listing_cache.observe(namespace, wakeup)
    monkeypatch.setattr(dsh_web, "_project_native_model_wire", MagicMock())
    frame = {"type": "item", "streamId": "follow-a", "value": {
        "type": "event", "event": {"type": event_type},
    }}

    async def incoming():
        yield SimpleNamespace(type=dsh_web.aiohttp.WSMsgType.TEXT, data=json.dumps(frame))

    websocket = SimpleNamespace(send_text=AsyncMock())
    try:
        await dsh_web._upstream_to_client(websocket, incoming(), context=context, streams=streams, user=_user())
        assert wakeup.is_set() is woken
        assert websocket.send_text.await_count == int(retained)
    finally:
        dispose()

@pytest.mark.asyncio
async def test_workspace_archive_authorizes_each_path_and_deduplicates_parent_selections(monkeypatch):
    context = _context()
    monkeypatch.setattr(dsh_web, '_resolve_scoped_surface_context', AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, '_resolve_terminal_target', AsyncMock(return_value=_executor_target()))
    resources = {path: SimpleNamespace(path=context.workspace_root + '/' + path, relative=path,
        scope=SimpleNamespace(root=context.workspace_root), history=False) for path in ['中文 目录', '中文 目录/child.txt', 'file.txt']}
    resolved = AsyncMock(side_effect=lambda _request, _context, _user, _scope, path: resources.get(path))
    monkeypatch.setattr(dsh_web, '_resolved_folder_resource_path', resolved)
    upstream = MagicMock(status=200, headers={'content-type': 'application/zip'})
    upstream.content.iter_chunked.return_value = iter(())
    session = SimpleNamespace(request=AsyncMock(return_value=upstream))
    monkeypatch.setattr(dsh_web, '_get_proxy_session', AsyncMock(return_value=session))
    form = dsh_web.DshWorkspaceArchiveForm(entries=[{'path': path, 'name': path.rsplit('/', 1)[-1]} for path in resources])
    response = await dsh_web.archive_dsh_workspace_files(SimpleNamespace(), context.chat_id, form, _user())
    assert resolved.await_count == 3
    assert urlsplit(session.request.call_args.args[1]).path == '/files/workspace/archive'
    payload = session.request.call_args.kwargs['json']
    assert payload['paths'] == [context.workspace_root + '/中文 目录', context.workspace_root + '/file.txt']
    assert payload['roots'] == [context.workspace_root] * 2
    assert payload['names'] == ['中文 目录', 'file.txt']
    assert '.dsh' in payload['exclude']
    assert response.headers['content-disposition'] == "attachment; filename*=UTF-8''download.zip"
    upstream.release()


@pytest.mark.asyncio
async def test_workspace_archive_refuses_foreign_paths_before_contacting_executor(monkeypatch):
    context = _context()
    monkeypatch.setattr(dsh_web, '_resolve_scoped_surface_context', AsyncMock(return_value=context))
    target = AsyncMock()
    monkeypatch.setattr(dsh_web, '_resolve_terminal_target', target)
    form = dsh_web.DshWorkspaceArchiveForm(entries=[{'path': '../../foreign/file.txt', 'name': 'file.txt'}])
    with pytest.raises(HTTPException) as error:
        await dsh_web.archive_dsh_workspace_files(SimpleNamespace(), context.chat_id, form, _user())
    assert error.value.status_code == 400
    target.assert_not_awaited()


@pytest.mark.asyncio
async def test_workspace_archive_reports_old_executor_and_releases_response(monkeypatch):
    context = _context()
    monkeypatch.setattr(dsh_web, '_resolve_scoped_surface_context', AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, '_resolve_terminal_target', AsyncMock(return_value=_executor_target()))
    upstream = MagicMock(status=404)
    monkeypatch.setattr(dsh_web, '_get_proxy_session', AsyncMock(return_value=SimpleNamespace(request=AsyncMock(return_value=upstream))))
    form = dsh_web.DshWorkspaceArchiveForm(entries=[{'path': 'file.txt', 'name': 'file.txt'}])
    with pytest.raises(HTTPException) as error:
        await dsh_web.archive_dsh_workspace_files(SimpleNamespace(), context.chat_id, form, _user())
    assert error.value.status_code == 503
    assert error.value.detail == {'code': 'workspace-updating'}
    upstream.release.assert_called_once()
