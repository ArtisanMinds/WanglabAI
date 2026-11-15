"""New-file gestures use the existing exclusive writer in both runtime generations."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from open_webui.routers import agent_files, dsh_web
from wangh.runtime import gateway


def upload(name="notes.md", content=b""):
    multipart = httpx.Request("POST", "http://workspace/create", files={"file": (name, content)})
    body = multipart.read()

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request({"type": "http", "method": "POST", "path": "/workspace/create",
        "headers": [(key.lower(), value) for key, value in multipart.headers.raw], "query_string": b""}, receive)


@pytest.mark.asyncio
async def test_create_uses_existing_gateway_and_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    scope = agent_files.WorkspaceScope("owner", None, None, str(tmp_path))
    owner = SimpleNamespace(id="owner")
    target = dsh_web.DshProxyTarget("http://executor/agent", {"Authorization": "Bearer test-key"}, {}, "policy", "default", True)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=target))
    calls = []

    async def terminal(scoped, method, route, identity, *, payload):
        assert scoped.headers != target.headers
        assert method == "POST" and route == "executor/v1/fs"
        assert identity == "conversation-terminal"
        calls.append(payload)
        try:
            result = gateway._executor_fs_operation({"cwd": str(tmp_path)}, payload)
            return 200, json.dumps(result).encode()
        except HTTPException as error:
            return error.status_code, json.dumps({"detail": error.detail}).encode()

    monkeypatch.setattr(dsh_web, "_terminal_http", terminal)
    result = await agent_files._create_empty_workspace_file(upload(), owner, "docs", scope, session_id="conversation-terminal")
    path = tmp_path / "docs/notes.md"
    assert result == {"path": str(path), "size": 0}
    assert path.read_bytes() == b""
    path.write_bytes(b"existing data")
    with pytest.raises(HTTPException) as failure:
        await agent_files._create_empty_workspace_file(upload(), owner, "docs", scope, session_id="conversation-terminal")
    assert failure.value.status_code == 409
    assert failure.value.detail == "A file with this name already exists"
    assert path.read_bytes() == b"existing data"
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("name, content", [("../outside.md", b""), ("nested/file.md", b""), ("notes.md", b"unexpected")])
async def test_invalid_create_never_reaches_executor(tmp_path, monkeypatch, name, content):
    resolve = AsyncMock()
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve)
    scope = agent_files.WorkspaceScope("owner", None, None, str(tmp_path))
    with pytest.raises(HTTPException) as failure:
        await agent_files._create_empty_workspace_file(upload(name, content), SimpleNamespace(id="owner"), ".", scope, session_id=None)
    assert failure.value.status_code == 400
    resolve.assert_not_called()
