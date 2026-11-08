import asyncio
import io
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils import agent_workspace


def test_workspace_identity_is_stable_and_private():
    first = agent_workspace.workspace_key("user-a")
    second = agent_workspace.workspace_key("user-b")

    assert len(first) == 64
    assert first == agent_workspace.workspace_key("user-a")
    assert first != second


def test_conversation_workspace_isolated_until_a_project_is_selected():
    first = agent_workspace.conversation_workspace_path(None, "user-a", "chat-a")
    repeated = agent_workspace.conversation_workspace_path(None, "user-a", "chat-a")
    second = agent_workspace.conversation_workspace_path(None, "user-a", "chat-b")

    assert first == (
        "/home/user/workspace/.wangh/chats/"
        f"{agent_workspace.workspace_key('user-a:chat-a')}"
    )
    assert first == repeated
    assert first != second
    assert first != agent_workspace.conversation_workspace_path(
        None, "user-b", "chat-a"
    )
    assert agent_workspace.conversation_workspace_path(7, "user-a", "chat-a") == (
        "/home/user/workspace/.projects/7"
    )
    assert agent_workspace.conversation_workspace_path(7, "user-b", "chat-b") == (
        "/home/user/workspace/.projects/7"
    )


@pytest.mark.parametrize("chat_id", ["", ".", "..", "nested/chat", "nested\\chat"])
def test_conversation_workspace_rejects_invalid_chat_path_segments(chat_id):
    with pytest.raises(ValueError, match="Invalid conversation workspace id"):
        agent_workspace.conversation_workspace_path(None, "user-a", chat_id)


@pytest.mark.parametrize("state,expected_chat", [
    ({}, "chat-a"),
    ({"workspace_root": "/home/user/workspace/.folders/shared"}, "chat-a"),
    ({"workspace_root": "/home/user/workspace/.projects/7"}, "chat-a"),
    ({"workspace_root": "/home/user/workspace/.wangh/chats/native"}, "native"),
    ({"workspace_root": "/home/user/workspace/.wangh/chats/native",
      "workspace_folder_selected": True}, "chat-a"),
    ({"workspace_root": "/home/user/workspace/.folders/shared",
      "workspace_private_root": "/home/user/workspace/.wangh/chats/branch",
      "workspace_folder_id": "shared"}, "branch"),
    ({"workspace_private_root": "/home/user/workspace/.folders/shared"}, "chat-a"),
])
def test_private_copy_source_excludes_shared_workspace(state, expected_chat):
    expected = (agent_workspace.conversation_workspace_path(None, "user-a", "chat-a")
                if expected_chat == "chat-a"
                else f"/home/user/workspace/.wangh/chats/{expected_chat}")
    assert agent_workspace.conversation_private_workspace_root("user-a", "chat-a", state) == expected


def _load_gateway():
    path = Path(__file__).parents[4] / "wangh" / "runtime" / "gateway.py"
    spec = importlib.util.spec_from_file_location("wanglab_agent_gateway", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_gateway_reports_provisioned_workspace_quota_state(monkeypatch, tmp_path):
    gateway = _load_gateway()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "sample.bin").write_bytes(b"1234")
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "1024")
    monkeypatch.setenv("AGENT_WORKSPACE_PROJECT_ID", "424242")
    monkeypatch.setenv("AGENT_WORKSPACE_HARD_QUOTA", "1")
    request = SimpleNamespace(headers={"x-workspace-quota-bytes": "999999"})

    result = asyncio.run(gateway.workspace_status(request))

    assert result["project_id"] == 424242
    assert result["quota_bytes"] == 1024
    assert result["used_bytes"] == 4
    assert result["available_bytes"] == 1020
    assert result["hard_quota"] is True
    assert result["upload_quota"] is True
    assert result["quota_reason"] == "XFS project quota"


def test_gateway_reports_aggregate_persistent_data_usage(monkeypatch, tmp_path):
    gateway = _load_gateway()
    persistent = tmp_path / "home"
    workspace = persistent / "workspace"
    state = persistent / ".wangh"
    workspace.mkdir(parents=True)
    state.mkdir(parents=True)
    (persistent / ".cache.bin").write_bytes(b"123")
    (state / "session.bin").write_bytes(b"4567")
    (workspace / "source.bin").write_bytes(b"89012")
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("AGENT_PERSISTENT_DATA_ROOT", str(persistent))
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "user-persistent")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "32")
    monkeypatch.setenv("AGENT_WORKSPACE_PROJECT_ID", "424242")
    monkeypatch.setenv("AGENT_WORKSPACE_HARD_QUOTA", "1")
    request = SimpleNamespace(headers={})

    result = asyncio.run(gateway.workspace_status(request))

    assert result["quota_scope"] == "user-persistent"
    assert result["used_bytes"] == 12
    assert result["scope_used_bytes"] == 12
    assert result["workspace_used_bytes"] == 5
    assert result["available_bytes"] == 20
    assert result["scope_available_bytes"] == 20
    assert result["quota_reason"] == "XFS project quota (user persistent data)"


def test_gateway_soft_upload_accounts_for_home_and_state(monkeypatch, tmp_path):
    gateway = _load_gateway()
    persistent = tmp_path / "home"
    workspace = persistent / "workspace"
    state = persistent / ".wangh"
    workspace.mkdir(parents=True)
    state.mkdir(parents=True)
    (persistent / ".cache.bin").write_bytes(b"123")
    (state / "session.bin").write_bytes(b"4567")
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("AGENT_PERSISTENT_DATA_ROOT", str(persistent))
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "user-persistent")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "7")
    monkeypatch.setenv("AGENT_WORKSPACE_HARD_QUOTA", "0")
    monkeypatch.delenv("AGENT_WORKSPACE_PROJECT_ID", raising=False)
    upload = UploadFile(filename="extra.bin", file=io.BytesIO(b"9"))

    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway._store_upload("uploads", upload))

    assert error.value.status_code == 413
    assert not (workspace / "uploads" / "extra.bin").exists()


def test_gateway_does_not_claim_unenforced_workspace_quota(monkeypatch, tmp_path):
    gateway = _load_gateway()
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", str(5 * 1024**3))
    monkeypatch.setenv("AGENT_WORKSPACE_HARD_QUOTA", "0")
    monkeypatch.delenv("AGENT_WORKSPACE_PROJECT_ID", raising=False)
    request = SimpleNamespace(headers={})

    result = asyncio.run(gateway.workspace_status(request))

    assert result["project_id"] is None
    assert result["quota_bytes"] == 5 * 1024**3
    assert result["hard_quota"] is False
    assert result["upload_quota"] is True
    assert result["quota_reason"] == "Workspace quota is tracked but not enforced"


def test_gateway_soft_quota_rejects_concurrent_safe_upload(monkeypatch, tmp_path):
    gateway = _load_gateway()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "existing.bin").write_bytes(b"123")
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "4")
    monkeypatch.setenv("AGENT_WORKSPACE_HARD_QUOTA", "0")
    monkeypatch.delenv("AGENT_WORKSPACE_PROJECT_ID", raising=False)
    upload = UploadFile(filename="extra.bin", file=io.BytesIO(b"45"))

    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway._store_upload("uploads", upload))

    assert error.value.status_code == 413
    assert not list((workspace / "uploads").glob("*.bin"))
    assert not list((workspace / "uploads").glob("*.upload"))


def test_gateway_soft_quota_commits_upload_within_limit(monkeypatch, tmp_path):
    gateway = _load_gateway()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "4")
    monkeypatch.setenv("AGENT_WORKSPACE_HARD_QUOTA", "0")
    monkeypatch.delenv("AGENT_WORKSPACE_PROJECT_ID", raising=False)
    upload = UploadFile(filename="ok.bin", file=io.BytesIO(b"1234"))

    result = asyncio.run(gateway._store_upload("uploads", upload))

    assert result["size"] == 4
    assert Path(result["path"]).read_bytes() == b"1234"


def test_agent_policy_routing_is_explicit_and_url_encoded():
    plain = {"url": "http://terminal:3000", "config": {}}
    disabled = {
        "url": "http://terminal:3000",
        "config": {
            "agent_policy_enabled": False,
            "agent_policy_id": "stale-policy",
        },
    }
    policy = {
        "url": "http://terminal:3000/",
        "config": {
            "agent_policy_enabled": True,
            "agent_policy_id": "python agents",
        },
    }

    assert agent_workspace.agent_terminal_base_url(plain) == "http://terminal:3000"
    assert agent_workspace.agent_terminal_base_url(disabled) == "http://terminal:3000"
    assert (
        agent_workspace.agent_terminal_base_url(policy)
        == "http://terminal:3000/p/python%20agents"
    )


def test_workspace_headers_are_metadata_only():
    headers = agent_workspace.workspace_headers(
        "user-a",
        identity_user_id="user-a",
        context_id="default",
    )

    assert headers["X-User-Id"] == "user-a"
    assert headers["X-Workspace-Id"] == agent_workspace.workspace_key("user-a")
    assert headers["X-Terminal-Context-Id"] == "default"
    assert headers["X-Workspace-Quota-Bytes"] == str(
        agent_workspace.AGENT_WORKSPACE_QUOTA_BYTES
    )
