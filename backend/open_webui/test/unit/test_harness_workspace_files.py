import os
import inspect
import json
from types import SimpleNamespace

from fastapi import HTTPException
import pytest
from starlette.requests import Request
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.routers import agent_files
from open_webui.utils import agent_workspace, harness_runtime


def _request(method="DELETE"):
    return Request(
        {
            "type": "http",
            "method": method,
            "path": "/api/v1/wanglab/agents/workspace/delete",
            "query_string": b"",
            "headers": [],
        }
    )


@pytest.mark.asyncio
async def test_consuming_proxied_json_runs_upstream_cleanup():
    released = False

    def release():
        nonlocal released
        released = True

    async def body():
        yield b'{"status":"ok"}'

    response = StreamingResponse(body(), background=BackgroundTask(release))

    assert await agent_files._response_body(response) == b'{"status":"ok"}'
    assert released is True
    assert response.background is None


@pytest.mark.asyncio
async def test_general_workspace_has_no_project_quota():
    request = _request("GET")
    user = type("User", (), {"id": "user-1"})()
    result = await agent_files.get_workspace_quota(request, project_id=None, user=user)

    assert result["used_bytes"] == 0
    assert result["quota_bytes"] == 0
    assert result["metered"] is False
    assert result["quota_scope"] == "general"


def test_file_only_message_becomes_harness_workspace_input():
    prompt = harness_runtime.extract_harness_prompt(
        {
            "messages": [
                {
                    "role": "user",
                    "content": "",
                    "files": [
                        {
                            "type": "workspace_file",
                            "path": "uploads/report.pdf",
                            "status": "ready",
                        }
                    ],
                }
            ]
        },
        {},
    )

    assert prompt.text == ""
    assert prompt.files == ("uploads/report.pdf",)
    assert prompt.content() == [
        {"type": "text", "text": "Workspace file: uploads/report.pdf"}
    ]


def test_harness_ignores_legacy_openwebui_file_attachments():
    prompt = harness_runtime.extract_harness_prompt(
        {
            "messages": [
                {
                    "role": "user",
                    "content": "Use only the Harness workspace",
                    "files": [
                        {
                            "type": "file",
                            "id": "legacy-openwebui-file",
                            "url": "legacy-openwebui-file",
                        }
                    ],
                }
            ]
        },
        {},
    )

    assert prompt.text == "Use only the Harness workspace"
    assert prompt.files == ()


def test_harness_preserves_only_relative_workspace_paths():
    prompt = harness_runtime.extract_harness_prompt(
        {
            "messages": [
                {
                    "role": "user",
                    "content": "Read these files",
                    "files": [
                        {"type": "workspace_file", "path": "notes/plan.txt"},
                        {
                            "type": "workspace_file",
                            "path": "/home/user/workspace/secret",
                        },
                        {"type": "workspace_file", "path": "notes/../secret"},
                    ],
                }
            ]
        },
        {},
    )

    assert prompt.files == ("notes/plan.txt",)


def test_file_only_legacy_attachment_is_not_harness_input():
    with pytest.raises(harness_runtime.HarnessRuntimeError):
        harness_runtime.extract_harness_prompt(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": "",
                        "files": [{"type": "file", "id": "legacy-openwebui-file"}],
                    }
                ]
            },
            {},
        )


def test_workspace_api_maps_terminal_paths_to_browser_paths():
    scope = agent_files.WorkspaceScope(
        "user-a", 7, None, agent_workspace.project_workspace_path(7)
    )
    assert scope.relative_path(scope.root) == "."
    assert (
        scope.relative_path(f"{scope.root}/reports/result.txt") == "reports/result.txt"
    )

    entry = agent_files._entry(
        ".", {"name": "uploads", "type": "directory", "modified": 123}
    )
    assert entry == {
        "type": "directory",
        "path": "uploads",
        "name": "uploads",
        "size": None,
        "content_type": None,
        "status": "ready",
        "modified": 123,
    }

    nested = agent_files._entry(
        "uploads", {"name": "report.pdf", "type": "file", "size": 42}
    )
    assert nested["path"] == "uploads/report.pdf"
    assert nested["type"] == "workspace_file"
    assert nested["size"] == 42


def test_project_terminal_paths_and_ledger_namespaces_are_isolated():
    first = agent_files.WorkspaceScope(
        "user-a", 101, None, agent_workspace.project_workspace_path(101)
    )
    second = agent_files.WorkspaceScope(
        "user-a", 202, None, agent_workspace.project_workspace_path(202)
    )
    assert first.root != second.root
    assert first.terminal_path("src/main.py") == (
        "/home/user/workspace/.projects/101/src/main.py"
    )
    assert second.terminal_path("src/main.py") == (
        "/home/user/workspace/.projects/202/src/main.py"
    )
    assert first.storage_id == f"{agent_files.workspace_key('user-a')}:project:101"
    assert second.storage_id == f"{agent_files.workspace_key('user-a')}:project:202"


def test_general_terminal_paths_are_user_isolated():
    first = agent_files.WorkspaceScope(
        "user-a", None, None, agent_workspace.general_workspace_path("user-a")
    )
    second = agent_files.WorkspaceScope(
        "user-b", None, None, agent_workspace.general_workspace_path("user-b")
    )
    assert first.root != second.root
    assert first.terminal_path("src/main.py") == f"{first.root}/src/main.py"
    assert (
        first.relative_path(f"{first.root}/reports/result.txt") == "reports/result.txt"
    )
    assert (
        second.relative_path(f"{second.root}/reports/result.txt")
        == "reports/result.txt"
    )


@pytest.mark.asyncio
async def test_general_upload_is_not_recorded_in_storage_ledger(monkeypatch):
    user = SimpleNamespace(id="user-a")
    root = agent_workspace.general_workspace_path("user-a")

    async def ensure_workspace_root(*_args):
        return None

    async def proxy_json(_request, _user, terminal_path):
        assert terminal_path == "files/upload"
        return {"path": f"{root}/notes.txt", "size": 12}, 201

    def should_not_record(**_kwargs):
        raise AssertionError("general workspace must not use StorageLedger")

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files.StorageLedger, "record_file", should_not_record)

    result = await agent_files.upload_workspace_file(
        _request("POST"), directory=".", project_id=None, user=user
    )

    assert result["path"] == "notes.txt"
    assert result["metered"] is False


@pytest.mark.asyncio
async def test_scoped_upload_routes_to_the_bound_dsh_session(monkeypatch):
    user = SimpleNamespace(id="user-a")
    root = agent_workspace.conversation_workspace_path(None, user.id, "chat-a")
    scope = agent_files.WorkspaceScope(user.id, None, None, root)
    calls = []

    async def ensure_workspace_root(request, _user, _scope, *, session_id=None):
        calls.append(("ensure", session_id, request.headers.get("x-session-id")))

    async def proxy_json(proxied, _user, terminal_path):
        calls.append((terminal_path, proxied.headers.get("x-session-id")))
        return {"path": f"{root}/notes.txt", "size": 12}, 201

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)

    result = await agent_files.upload_to_workspace(
        _request("POST"),
        user,
        ".",
        scope,
        session_id="dsh-a",
    )

    assert result["path"] == "notes.txt"
    assert calls == [("ensure", "dsh-a", None), ("files/upload", "dsh-a")]


@pytest.mark.asyncio
async def test_general_root_is_created_with_one_terminal_call(monkeypatch):
    user = SimpleNamespace(id="user-a")
    calls = []
    agent_files._workspace_roots_ready.clear()

    async def proxy_json(proxied, _user, terminal_path):
        body = await proxied.body() if proxied.method == "POST" else b""
        calls.append(
            (
                proxied.method,
                terminal_path,
                proxied.query_params.get("directory"),
                body,
            )
        )
        return {}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    scope = agent_files._workspace_scope(user, None)
    await agent_files._ensure_workspace_root(_request("GET"), user, scope)

    root = agent_workspace.general_workspace_path("user-a")
    assert calls == [
        ("POST", "files/mkdir", None, json.dumps({"path": root}).encode("utf-8")),
    ]


@pytest.mark.asyncio
async def test_project_access_is_owner_scoped_before_terminal(monkeypatch):
    calls = []

    def lookup(project_id, user_id):
        calls.append(("project", project_id, user_id))
        return None

    async def terminal_should_not_be_touched(*_args):
        calls.append(("terminal",))
        raise AssertionError("a foreign project must be rejected before Terminal")

    monkeypatch.setattr(agent_files.Projects, "get_project_by_id", lookup)
    monkeypatch.setattr(agent_files, "_proxy_json", terminal_should_not_be_touched)

    with pytest.raises(HTTPException) as error:
        await agent_files.list_workspace_files(
            _request("GET"),
            path=".",
            project_id=101,
            user=SimpleNamespace(id="user-b"),
        )

    assert error.value.status_code == 404
    assert calls == [("project", 101, "user-b")]


@pytest.mark.asyncio
async def test_project_upload_defaults_to_private_attachments_directory(monkeypatch):
    user = SimpleNamespace(id="user-a")
    project = SimpleNamespace(quota_bytes=512)
    calls = []
    ledger_record = {}

    monkeypatch.setattr(
        agent_files.Projects,
        "get_project_by_id",
        lambda project_id, user_id: (
            project if project_id == 7 and user_id == user.id else None
        ),
    )

    async def ensure_workspace_root(_request, _user, scope):
        calls.append(("ensure", scope.project_id))

    async def proxy_json(proxied, _user, terminal_path):
        calls.append(("proxy", terminal_path, proxied.query_params.get("directory")))
        return {
            "path": "/home/user/workspace/.projects/7/.attachments/report.pdf",
            "size": 12,
        }, 201

    def record_file(**kwargs):
        ledger_record.update(kwargs)
        return object()

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files.StorageLedger, "record_file", record_file)

    default_directory = (
        inspect.signature(agent_files.upload_workspace_file)
        .parameters["directory"]
        .default.default
    )
    assert default_directory == agent_files.DEFAULT_UPLOAD_DIRECTORY == ".attachments"

    result = await agent_files.upload_workspace_file(
        _request("POST"),
        directory=default_directory,
        project_id=7,
        user=user,
    )

    assert calls == [
        (
            "ensure",
            7,
        ),
        (
            "proxy",
            "files/upload",
            "/home/user/workspace/.projects/7/.attachments",
        ),
    ]
    assert result["path"] == ".attachments/report.pdf"
    assert ledger_record["workspace_id"] == (
        f"{agent_files.workspace_key('user-a')}:project:7"
    )
    assert ledger_record["path"] == ".attachments/report.pdf"
    assert ledger_record["quota_bytes"] == 512


@pytest.mark.asyncio
async def test_project_quota_uses_project_value_but_respects_global_cap(monkeypatch):
    global_limit = 1024
    project = SimpleNamespace(quota_bytes=256)
    user = SimpleNamespace(id="user-a")
    observed = []

    monkeypatch.setattr(agent_files, "AGENT_WORKSPACE_QUOTA_BYTES", global_limit)
    monkeypatch.setattr(
        agent_files.Projects, "get_project_by_id", lambda *_args: project
    )

    async def list_workspace(*_args):
        return {"path": ".", "entries": []}

    class Ledger:
        @staticmethod
        def quota_status(**kwargs):
            observed.append(kwargs)
            quota = kwargs["quota_bytes"]
            return SimpleNamespace(
                model_dump=lambda: {
                    "user_id": kwargs["user_id"],
                    "workspace_id": kwargs["workspace_id"],
                    "quota_bytes": quota,
                    "used_bytes": 0,
                    "available_bytes": quota,
                }
            )

    monkeypatch.setattr(agent_files, "_list", list_workspace)
    monkeypatch.setattr(agent_files, "StorageLedger", Ledger)

    result = await agent_files.get_workspace_quota(
        _request("GET"), project_id=7, user=user
    )
    assert result["quota_bytes"] == 256
    assert observed[-1]["workspace_id"] == (
        f"{agent_files.workspace_key('user-a')}:project:7"
    )
    assert observed[-1]["quota_bytes"] == 256

    project.quota_bytes = global_limit * 4
    capped = await agent_files.get_workspace_quota(
        _request("GET"), project_id=7, user=user
    )
    assert capped["quota_bytes"] == global_limit
    assert observed[-1]["quota_bytes"] == global_limit


@pytest.mark.asyncio
async def test_soft_delete_moves_to_terminal_trash_before_marking_ledger(monkeypatch):
    calls = []
    ledger = []

    async def proxy_json(request, user, terminal_path):
        calls.append((request.method, terminal_path, await request.json()))
        return {
            "path": "/home/user/workspace/.projects/7/notes.txt",
            "type": "file",
            "trash_id": calls[-1][2]["trash_id"],
        }, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files, "_agent_terminal_id", lambda *_args: "terminal")

    async def ensure_workspace_root(*_args):
        return None

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(
        agent_files.Projects,
        "get_project_by_id",
        lambda project_id, _user_id: (
            SimpleNamespace(quota_bytes=1024) if project_id == 7 else None
        ),
    )
    monkeypatch.setattr(
        agent_files.StorageLedger,
        "mark_deleted",
        lambda **kwargs: ledger.append(kwargs) or object(),
    )
    user = type("User", (), {"id": "user-1"})()

    result = await agent_files.delete_workspace_entry(
        _request(), path="notes.txt", project_id=7, purge=False, user=user
    )

    assert calls[0][0:2] == ("POST", "files/trash")
    assert calls[0][2]["path"] == "/home/user/workspace/.projects/7/notes.txt"
    assert len(calls[0][2]["trash_id"]) == 32
    assert ledger[0]["metadata"]["trash_id"] == calls[0][2]["trash_id"]
    assert result["storage_status"] == "deleted"


@pytest.mark.asyncio
async def test_empty_trash_purges_physical_bytes_before_ledger(monkeypatch):
    order = []

    async def proxy_json(request, _user, terminal_path):
        order.append(("physical", terminal_path, await request.json()))
        return {"purged": 2}, 200

    def purge_deleted(**_kwargs):
        order.append(("ledger",))
        return 3

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files, "_agent_terminal_id", lambda *_args: "terminal")

    async def ensure_workspace_root(*_args):
        return None

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(
        agent_files.Projects,
        "get_project_by_id",
        lambda project_id, _user_id: (
            SimpleNamespace(quota_bytes=1024) if project_id == 7 else None
        ),
    )
    monkeypatch.setattr(agent_files.StorageLedger, "purge_deleted", purge_deleted)
    user = type("User", (), {"id": "user-1"})()

    result = await agent_files.purge_deleted_workspace_entries(
        _request("POST"), project_id=7, user=user
    )

    assert order == [
        ("physical", "files/trash/purge", {}),
        ("ledger",),
    ]
    assert result == {"status": True, "purged": 3, "physical_entries": 2}
