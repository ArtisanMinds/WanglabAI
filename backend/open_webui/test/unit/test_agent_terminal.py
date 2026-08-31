import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils import agent_terminal
from open_webui.utils import access_control
from open_webui.utils import tools
from open_webui.models.groups import Groups
from open_webui.routers import configs


def test_policy_match_accepts_equivalent_resource_units():
    expected = {
        "cpu_limit": "4.0",
        "memory_limit": str(4 * 1024**3),
        "storage": str(5 * 1024**3),
        "storage_mode": "workspace",
        "idle_timeout_minutes": 30,
    }
    actual = {
        "cpu_limit": "4",
        "memory_limit": "4Gi",
        "storage": "5Gi",
        "storage_mode": "workspace",
        "idle_timeout_minutes": "30",
        "image": "open-terminal:latest",
    }

    assert agent_terminal.policy_matches(actual, expected)


def test_policy_match_rejects_lower_or_shared_limits():
    expected = {
        "cpu_limit": "4",
        "memory_limit": "4Gi",
        "storage": "5Gi",
        "storage_mode": "workspace",
        "idle_timeout_minutes": 30,
    }

    assert not agent_terminal.policy_matches(
        {**expected, "memory_limit": "2Gi"}, expected
    )
    assert not agent_terminal.policy_matches(
        {**expected, "storage_mode": "shared"}, expected
    )
    assert not agent_terminal.policy_matches(
        {**expected, "idle_timeout_minutes": 0}, expected
    )


def test_expected_agent_policy_enables_idle_reaping():
    policy = agent_terminal.expected_agent_policy()

    assert policy["idle_timeout_minutes"] == 30
    assert "DSH_HOME" not in policy["env"]
    assert "DSH_PERMISSION_MODE" not in policy["env"]
    assert policy["env"]["AGENT_MAX_CONCURRENT_JOBS_PER_USER"] == "4"
    assert policy["env"]["OPEN_TERMINAL_MAX_SESSIONS"] == "4"
    assert policy["env"]["AGENT_EXECUTOR_MAX_TERMINALS"] == "4"


def test_agent_terminal_connection_prefers_configured_authorized_policy(monkeypatch):
    connections = [
        {
            "id": "fallback",
            "enabled": True,
            "config": {"agent_policy_enabled": True},
        },
        {
            "id": "preferred",
            "enabled": True,
            "config": {"agent_policy_enabled": True},
        },
        {
            "id": "disabled",
            "enabled": False,
            "config": {"agent_policy_enabled": True},
        },
    ]
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(TERMINAL_SERVER_CONNECTIONS=connections)
            )
        )
    )
    user = SimpleNamespace(id="user-a")
    monkeypatch.setattr(Groups, "get_groups_by_member_id", lambda _user_id: [])
    monkeypatch.setattr(
        access_control,
        "has_connection_access",
        lambda _user, connection, _group_ids: connection["id"] != "fallback",
    )
    monkeypatch.setattr(agent_terminal, "AGENT_DEFAULT_TERMINAL_ID", "preferred")

    assert (
        agent_terminal.get_agent_terminal_connection(request, user)["id"]
        == "preferred"
    )


def test_agent_terminal_connection_rejects_missing_authorized_policy(monkeypatch):
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(
                    TERMINAL_SERVER_CONNECTIONS=[
                        {
                            "id": "plain-terminal",
                            "enabled": True,
                            "config": {"agent_policy_enabled": False},
                        }
                    ]
                )
            )
        )
    )
    monkeypatch.setattr(Groups, "get_groups_by_member_id", lambda _user_id: [])

    with pytest.raises(HTTPException) as error:
        agent_terminal.get_agent_terminal_connection(
            request, SimpleNamespace(id="user-a")
        )

    assert error.value.status_code == 503


def test_agent_session_auth_header_is_refreshed_per_tool_call(monkeypatch):
    issued = []

    def create_token(data, expires_delta=None):
        issued.append((data, expires_delta))
        return f"fresh-{len(issued)}"

    monkeypatch.setattr(tools, "create_token", create_token)
    request = SimpleNamespace(
        state=SimpleNamespace(agent_runtime_dispatch=True),
    )
    original = {"Authorization": "Bearer expired", "X-Test": "kept"}

    first = tools._refresh_agent_session_headers(request, "user-a", original)
    second = tools._refresh_agent_session_headers(request, "user-a", original)

    assert first["Authorization"] == "Bearer fresh-1"
    assert second["Authorization"] == "Bearer fresh-2"
    assert first["X-Test"] == "kept"
    assert original["Authorization"] == "Bearer expired"
    assert [item[0] for item in issued] == [{"id": "user-a"}, {"id": "user-a"}]


def test_admin_config_router_does_not_expose_terminal_server_management():
    assert not any(route.path == "/terminal_servers" for route in configs.router.routes)


def test_config_import_export_projection_removes_legacy_remote_capabilities():
    source = {
        "version": 7,
        "model": {"kept": True},
        "direct": {"enable": True},
        "tool_server": {"connections": [{"url": "https://tool.invalid"}]},
        "tool_servers": [{"url": "https://tool-plural.invalid"}],
        "terminal_server": {
            "connections": [{"url": "http://terminal.internal", "key": "secret"}]
        },
        "terminal_servers": [{"url": "http://terminal-plural.internal"}],
        "ui": {
            "toolServers": [{"url": "https://browser-tool.invalid"}],
            "terminalServers": [{"url": "http://browser-terminal.invalid"}],
            "directConnections": [{"url": "https://direct.invalid"}],
            "theme": "dark",
        },
    }

    projected = configs.without_legacy_config(source)

    assert projected == {
        "version": 7,
        "model": {"kept": True},
        "ui": {"theme": "dark"},
    }
    # The projection must not mutate the object supplied by the caller.
    assert source["terminal_server"]["connections"][0]["key"] == "secret"
