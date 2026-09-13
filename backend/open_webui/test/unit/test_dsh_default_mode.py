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
    assert result == {"default": "research", "default_permission": "workspace-write", "items": [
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
