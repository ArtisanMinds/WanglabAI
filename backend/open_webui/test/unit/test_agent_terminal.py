import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils import agent_terminal
from open_webui.utils import tools
from open_webui.routers import configs


def test_policy_match_accepts_equivalent_resource_units():
    expected = {
        "cpu_limit": "4.0",
        "memory_limit": str(4 * 1024**3),
        "storage": str(5 * 1024**3),
        "storage_mode": "per-user",
    }
    actual = {
        "cpu_limit": "4",
        "memory_limit": "4Gi",
        "storage": "5Gi",
        "storage_mode": "per-user",
        "image": "open-terminal:latest",
    }

    assert agent_terminal.policy_matches(actual, expected)


def test_policy_match_rejects_lower_or_shared_limits():
    expected = {
        "cpu_limit": "4",
        "memory_limit": "4Gi",
        "storage": "5Gi",
        "storage_mode": "per-user",
    }

    assert not agent_terminal.policy_matches(
        {**expected, "memory_limit": "2Gi"}, expected
    )
    assert not agent_terminal.policy_matches(
        {**expected, "storage_mode": "shared"}, expected
    )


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


def test_terminal_specs_use_policy_endpoint(monkeypatch):
    captured = []
    configured = []

    async def ensure_policy(connection):
        configured.append(connection["id"])

    async def get_servers(configs):
        captured.extend(configs)
        return [{"id": config["info"]["id"]} for config in configs]

    monkeypatch.setattr(agent_terminal, "ensure_agent_terminal_policy", ensure_policy)
    monkeypatch.setattr(tools, "get_tool_servers_data", get_servers)
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(
                    TERMINAL_SERVER_CONNECTIONS=[
                        {
                            "id": "agent-terminal",
                            "name": "Agent Terminal",
                            "url": "http://terminals:3000",
                            "key": "key",
                            "auth_type": "bearer",
                            "enabled": True,
                            "path": "/custom-openapi.json",
                            "config": {
                                "agent_policy_enabled": True,
                                "agent_policy_id": "wanglab-private",
                            },
                        }
                    ]
                ),
                redis=None,
            )
        )
    )

    result = asyncio.run(tools.set_terminal_servers(request))

    assert result == [{"id": "agent-terminal"}]
    assert configured == ["agent-terminal"]
    assert captured[0]["url"] == "http://terminals:3000/p/wanglab-private"
    assert captured[0]["path"] == "/openapi.json"


def test_terminal_config_is_not_saved_when_candidate_validation_fails(monkeypatch):
    saved = []

    class Config:
        TERMINAL_SERVER_CONNECTIONS = [{"id": "existing"}]

        def __setattr__(self, name, value):
            if name == "TERMINAL_SERVER_CONNECTIONS":
                saved.append(value)
            super().__setattr__(name, value)

    async def fail_validation(_connections):
        raise RuntimeError("invalid terminal policy")

    monkeypatch.setattr(configs, "load_terminal_servers", fail_validation)
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(config=Config(), TERMINAL_SERVERS=[], redis=None)
        )
    )
    form = configs.TerminalServersConfigForm(
        TERMINAL_SERVER_CONNECTIONS=[
            configs.TerminalServerConnection(
                id="candidate",
                name="Candidate",
                url="http://terminal:3000",
            )
        ]
    )

    try:
        asyncio.run(configs.set_terminal_servers_config(request, form, user=object()))
    except RuntimeError as exc:
        assert str(exc) == "invalid terminal policy"
    else:
        raise AssertionError("candidate validation should fail")

    assert saved == []
    assert request.app.state.config.TERMINAL_SERVER_CONNECTIONS == [{"id": "existing"}]


def test_tool_http_session_is_reused_and_closed(monkeypatch):
    created = []

    class Session:
        closed = False

        async def close(self):
            self.closed = True

    def new_session():
        session = Session()
        created.append(session)
        return session

    async def exercise():
        tools._tool_http_session = None
        first = await tools.get_tool_http_session()
        second = await tools.get_tool_http_session()
        await tools.close_tool_http_session()
        return first, second

    monkeypatch.setattr(tools, "_new_tool_http_session", new_session)
    first, second = asyncio.run(exercise())

    assert first is second
    assert created == [first]
    assert first.closed is True
    assert tools._tool_http_session is None
