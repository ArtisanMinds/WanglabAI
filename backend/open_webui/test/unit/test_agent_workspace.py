import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from unittest.mock import patch

from open_webui.utils import agent_workspace


def test_workspace_paths_are_private_and_metadata_is_written_atomically(tmp_path):
    with (
        patch.object(agent_workspace, "AGENT_WORKSPACE_ROOT", tmp_path),
        patch.object(agent_workspace, "AGENT_WORKSPACE_QUOTA_MODE", "off"),
    ):
        first = agent_workspace.ensure_workspace("user-a")
        second = agent_workspace.ensure_workspace("user-b")

        assert first != second
        assert first.name == agent_workspace.workspace_key("user-a")
        assert second.name == agent_workspace.workspace_key("user-b")
        assert (first / ".wanglab-workspace.json").is_file()
        assert not list(first.glob("*.tmp-*"))


def test_xfs_mount_without_a_project_limit_is_not_reported_as_enforced(tmp_path):
    with (
        patch.object(agent_workspace, "AGENT_WORKSPACE_ROOT", tmp_path),
        patch.object(agent_workspace, "AGENT_WORKSPACE_QUOTA_MODE", "off"),
        patch.object(agent_workspace, "_mount_info", return_value=("xfs", {"pquota"})),
        patch.object(agent_workspace.shutil, "which", return_value=None),
    ):
        status = agent_workspace.workspace_status("user-a")

    assert status["hard_quota"] is False
    assert status["quota_reason"] == "xfsprogs is not installed"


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


def test_workspace_headers_keep_user_and_terminal_context_separate(tmp_path):
    with (
        patch.object(agent_workspace, "AGENT_WORKSPACE_ROOT", tmp_path),
        patch.object(agent_workspace, "AGENT_WORKSPACE_QUOTA_MODE", "off"),
    ):
        headers = agent_workspace.workspace_headers(
            "user-a",
            identity_user_id="user-a",
            context_id="chat:chat-a",
        )

    assert headers["X-User-Id"] == "user-a"
    assert headers["X-Workspace-Id"] == agent_workspace.workspace_key("user-a")
    assert headers["X-Terminal-Context-Id"] == "chat:chat-a"


def test_workspace_status_reuses_short_lived_usage_cache(tmp_path):
    with (
        patch.object(agent_workspace, "AGENT_WORKSPACE_ROOT", tmp_path),
        patch.object(agent_workspace, "AGENT_WORKSPACE_QUOTA_MODE", "off"),
        patch.object(agent_workspace, "AGENT_WORKSPACE_USAGE_CACHE_TTL_SECONDS", 60),
        patch.object(
            agent_workspace, "_project_quota_status", return_value=(False, "off")
        ),
    ):
        workspace = agent_workspace.ensure_workspace("user-a")
        (workspace / "first.txt").write_bytes(b"first")
        first = agent_workspace.workspace_status("user-a")
        (workspace / "second.txt").write_bytes(b"second")
        cached = agent_workspace.workspace_status("user-a")
        fresh = agent_workspace.workspace_usage_bytes("user-a")

    assert cached["used_bytes"] == first["used_bytes"]
    assert fresh > cached["used_bytes"]
