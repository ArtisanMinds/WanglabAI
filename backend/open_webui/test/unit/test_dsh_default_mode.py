import asyncio
import importlib
from types import SimpleNamespace

import pytest

from open_webui.routers import dsh_web


def test_market_lists_only_builtin_and_owned_modes():
    user = SimpleNamespace(settings={"wangh": {"agent_modes": {
        "default": "research",
        "items": {"research": {"name": "Research", "base": "standard"}},
    }}})
    result = asyncio.run(dsh_web.get_dsh_agent_modes(user))
    assert result == {"default": "research", "default_permission": "workspace-write", "capability_defaults": {
        "minimal": {"fetch": True, "image": False, "professional_search": False},
        "standard": {"image": False, "professional_search": False, "subagents": False, "workflow": False, "goal": False},
    }, "items": [
        {"id": "minimal", "name": "Chat"}, {"id": "standard", "name": "Work"},
        {"id": "research", "name": "Research"},
    ]}
    other = asyncio.run(dsh_web.get_dsh_agent_modes(SimpleNamespace(settings={})))
    assert [item["id"] for item in other["items"]] == ["minimal", "standard"]
    assert other["default"] == "minimal"


def test_default_mode_updates_only_its_user_setting(monkeypatch):
    document = {"default": "standard", "default_permission": "read-only", "items": {"research": {"base": "minimal"}}}
    user = SimpleNamespace(id="mode-owner", settings={"language": "zh-CN", "wangh": {"agent_modes": document}})

    def update(user_id, mutate):
        assert user_id == user.id
        return mutate(document)

    monkeypatch.setattr(dsh_web.Users, "update_wangh_agent_modes_by_id", update)
    assert asyncio.run(dsh_web.set_dsh_default_agent_mode(dsh_web.DshDefaultModeForm(mode="research"), user)) == {"default": "research"}
    assert dsh_web._default_agent_mode(user)[0] == "research"
    assert user.settings["language"] == "zh-CN"
    assert user.settings["wangh"]["agent_modes"]["items"] == document["items"]
    assert dsh_web._default_terminal_permission(user) == "read-only"
    with pytest.raises(ValueError):
        dsh_web._set_default_agent_mode(user, "another-users-mode")


def test_default_permissions_are_user_scoped_and_preserve_modes(monkeypatch):
    user = SimpleNamespace(id="permission-owner", settings={"ui": {"textScale": 1.25}, "wangh": {"agent_modes": {
        "default": "research", "items": {"research": {"base": "standard"}},
    }}})
    monkeypatch.setattr(dsh_web.Users, "update_wangh_agent_modes_by_id", lambda user_id, mutate: (
        mutate(user.settings["wangh"]["agent_modes"]) if user_id == user.id else None
    ))
    result = asyncio.run(dsh_web.set_dsh_default_terminal_permission(
        dsh_web.DshDefaultPermissionForm(preset="read-only"), user
    ))
    assert result == {"default_permission": "read-only"}
    assert dsh_web._default_terminal_permission(user) == "read-only"
    assert dsh_web._default_terminal_permission(SimpleNamespace(settings={})) == "workspace-write"
    assert dsh_web._default_agent_mode(user)[0] == "research"
    assert user.settings["ui"] == {"textScale": 1.25}
    with pytest.raises(ValueError):
        dsh_web._set_default_terminal_permission(user, "invalid")


def test_optional_capability_defaults_are_user_scoped_and_keep_other_preferences(monkeypatch):
    documents = {
        "owner": {"default": "minimal", "default_permission": "read-only", "items": {
            "research": {"base": "standard", "tools": ["read"]},
        }},
        "other": {"default": "standard", "items": {}},
    }
    user = SimpleNamespace(id="owner", settings={"ui": {"textScale": 1.25}, "wangh": {"agent_modes": documents["owner"]}})

    def update(user_id, mutate):
        documents[user_id] = mutate(documents[user_id])
        return documents[user_id]

    monkeypatch.setattr(dsh_web.Users, "update_wangh_agent_modes_by_id", update)
    for capability in ("subagents", "workflow", "goal"):
        asyncio.run(dsh_web.set_dsh_default_mode_capability(
            dsh_web.DshDefaultCapabilityForm(mode="standard", capability=capability, enabled=True), user
        ))
    result = asyncio.run(dsh_web.set_dsh_default_mode_capability(
        dsh_web.DshDefaultCapabilityForm(mode="standard", capability="subagents", enabled=False), user
    ))
    assert result["capability_defaults"]["standard"] == {
        "image": False, "professional_search": False, "subagents": False, "workflow": True, "goal": True,
    }
    reloaded = SimpleNamespace(id="owner", settings={"wangh": {"agent_modes": documents["owner"]}})
    assert asyncio.run(dsh_web.get_dsh_agent_modes(reloaded))["capability_defaults"] == result["capability_defaults"]
    assert dsh_web._default_terminal_permission(reloaded) == "read-only"
    assert dsh_web._default_agent_mode(reloaded)[0] == "minimal"
    assert documents["owner"]["items"] == {"research": {"base": "standard", "tools": ["read"]}}
    assert "minimal" not in documents["owner"]["capability_defaults"]
    assert documents["other"] == {"default": "standard", "items": {}}
    assert user.settings["ui"] == {"textScale": 1.25}


@pytest.mark.parametrize("mode,capability", [("minimal", "workflow"), ("minimal", "search"), ("standard", "fetch"), ("standard", "terminal")])
def test_market_cannot_change_required_or_unavailable_capabilities(monkeypatch, mode, capability):
    save = []
    monkeypatch.setattr(dsh_web.Users, "update_wangh_agent_modes_by_id", lambda *_: save.append(True))
    with pytest.raises(ValueError, match="not configurable"):
        dsh_web._set_default_mode_capability(SimpleNamespace(id="owner"), mode, capability, False)
    assert save == []


@pytest.mark.parametrize("mode,chosen,expected,consent", [
    ("minimal", {"fetch": True}, ["read", "web_search"], False),
    ("minimal", {"image": True}, ["read", "generate_image"], False),
    ("standard", {"image": True}, ["read", "web_search", "generate_image"], False),
    ("standard", {"subagents": True}, ["read", "web_search", "subagent"], True),
    ("standard", {"workflow": True}, ["read", "web_search", "workflow"], True),
    ("standard", {"goal": True}, ["read", "web_search", "create_goal"], False),
    ("standard", {"subagents": False, "workflow": False, "goal": False}, ["read", "web_search"], False),
])
def test_new_conversation_applies_saved_optional_defaults_with_explicit_consent(monkeypatch, mode, chosen, expected, consent):
    user = SimpleNamespace(id="owner", settings={"wangh": {"agent_modes": {"capability_defaults": {mode: chosen}}}})
    calls = []

    async def target_rpc(_target, method, payload, *, rpc_id):
        calls.append((method, payload))
        if method == "tool.list":
            tools = [
                {"name": "read", "enabled": True, "required": True},
                {"name": "web_search", "enabled": mode == "standard", "required": mode == "standard"},
                {"name": "generate_image", "enabled": False, "required": False},
            ]
            if mode == "standard":
                tools.extend([
                    {"name": "subagent", "enabled": True, "group": "subagents"},
                    {"name": "workflow", "enabled": True, "group": "workflow"},
                    {"name": "create_goal", "enabled": True},
                ])
            return {"tools": tools}
        return payload

    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    asyncio.run(dsh_web._apply_agent_mode_capabilities(
        SimpleNamespace(), user, "fresh-conversation", mode
    ))
    assert calls == [
        ("tool.list", {"sessionId": "fresh-conversation"}),
        ("tool.select", {"sessionId": "fresh-conversation", "tools": expected, "subagentsEnabled": consent,
            **({"webToolOverrides": {"fetch": chosen["fetch"]}} if "fetch" in chosen else {})}),
    ]


@pytest.mark.parametrize("enabled", [False, True])
def test_chat_fetch_default_saves_explicit_choice_and_selects_real_tool(monkeypatch, enabled):
    document = {"items": {}}
    user = SimpleNamespace(id="owner", settings={"wangh": {"agent_modes": document}})
    monkeypatch.setattr(dsh_web.Users, "update_wangh_agent_modes_by_id", lambda _id, mutate: mutate(document))
    result = asyncio.run(dsh_web.set_dsh_default_mode_capability(
        dsh_web.DshDefaultCapabilityForm(mode="minimal", capability="fetch", enabled=enabled), user
    ))
    assert result["capability_defaults"]["minimal"]["fetch"] is enabled
    assert user.settings["wangh"]["agent_modes"]["capability_defaults"]["minimal"] == {"fetch": enabled}
    calls = []

    async def rpc(_target, method, payload, **_kwargs):
        calls.append((method, payload))
        return {"tools": [
            {"name": "web_search", "enabled": not enabled, "required": False},
            {"name": "web_fetch", "enabled": not enabled, "required": False},
        ]}

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    asyncio.run(dsh_web._apply_agent_mode_capabilities(None, user, "new-chat", "minimal"))
    # The single Search switch selects or clears both web tools together.
    assert calls[-1] == ("tool.select", {
        "sessionId": "new-chat", "tools": ["web_search", "web_fetch"] if enabled else [],
        "subagentsEnabled": False, "webToolOverrides": {"fetch": enabled},
    })


def test_unrelated_market_choice_preserves_model_fetch_default(monkeypatch):
    user = SimpleNamespace(id="owner", settings={"wangh": {"agent_modes": {"items": {}}}})
    monkeypatch.setattr(dsh_web.Users, "update_wangh_agent_modes_by_id", lambda _id, mutate: (
        mutate(user.settings["wangh"]["agent_modes"])
    ))
    asyncio.run(dsh_web.set_dsh_default_mode_capability(
        dsh_web.DshDefaultCapabilityForm(mode="minimal", capability="image", enabled=True), user
    ))
    assert user.settings["wangh"]["agent_modes"]["capability_defaults"]["minimal"] == {"image": True}
    calls = []

    async def rpc(_target, method, payload, **_kwargs):
        calls.append((method, payload))
        return {"tools": [
            {"name": "web_fetch", "enabled": False, "required": False},
            {"name": "generate_image", "enabled": False, "required": False},
        ]}

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    asyncio.run(dsh_web._apply_agent_mode_capabilities(None, user, "new-chat", "minimal"))
    assert calls[-1] == ("tool.select", {
        "sessionId": "new-chat", "tools": ["generate_image"], "subagentsEnabled": False,
    })


def test_chat_default_migration_preserves_unrelated_preferences(monkeypatch):
    import sqlalchemy as sa

    migration = importlib.import_module("open_webui.migrations.versions.f4a5b6c7d8e9_initialize_chat_mode")
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    users = sa.Table("user", metadata, sa.Column("id", sa.String, primary_key=True), sa.Column("settings", sa.JSON))
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(users.insert(), [
            {"id": "existing", "settings": {"ui": {"models": ["selected"]}, "wangh": {"agent_modes": {
                "default": "standard", "default_permission": "read-only", "items": {"research": {"base": "standard"}},
            }}}},
            {"id": "blank", "settings": None},
        ])
        monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
        migration.upgrade()
        rows = dict(connection.execute(sa.select(users)).all())
        assert rows["blank"]["wangh"]["agent_modes"]["default"] == "minimal"
        assert rows["existing"]["ui"] == {"models": ["selected"]}
        assert rows["existing"]["wangh"]["agent_modes"] == {
            "default": "minimal", "default_permission": "read-only", "items": {"research": {"base": "standard"}},
        }
