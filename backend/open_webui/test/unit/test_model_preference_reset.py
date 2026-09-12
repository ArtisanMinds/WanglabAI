import asyncio
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.users import User, Users, UserModel, UserSettings
from open_webui.routers import dsh_web, users


def test_retired_desktop_notifications_cannot_be_returned_or_saved_again(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    User.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    with Session(engine) as db:
        db.add(User(id="member", email="member@example.test", name="Member", role="user",
                    created_at=1, updated_at=1, last_active_at=1, settings={
                        "ui": {"notificationEnabled": True, "chatNotifications": False, "theme": "dark"},
                    }))
        db.commit()
        assert UserModel.model_validate(db.get(User, "member")).settings.ui == {"chatNotifications": False, "theme": "dark"}
        saved = Users.update_user_settings_by_id("member", {"ui": {"notificationEnabled": True, "chatNotifications": True}}, db=db)
        assert saved.settings.ui == {"chatNotifications": True}
        assert db.get(User, "member").settings["ui"] == {"chatNotifications": True}
    engine.dispose()


def test_release_defaults_are_permission_filtered_and_only_reset_once(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    User.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    catalog = {
        "deepseek-flash": {"id": "deepseek-flash"},
        "ChatGPT 5.6 sol": {"id": "ChatGPT 5.6 sol", "catalogModelId": "gpt-5.6-sol"},
    }
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_args, **_kwargs: catalog)
    with Session(engine) as db:
        db.add(User(id="member", email="member@example.test", name="Member", role="user",
                    created_at=1, updated_at=1, last_active_at=1, settings={
                        "ui": {"models": ["retired"], "pinnedModels": ["private-astra"], "theme": "dark"},
                        "wangh": {"reasoning_efforts": {"retired": "minimal"}, "custom_modes": ["keep"]},
                    }))
        db.commit()
        result = users._initialize_model_preferences(SimpleNamespace(), UserModel.model_validate(db.get(User, "member")), db)
        settings = result.settings.model_dump()
        assert settings["ui"]["models"] == ["deepseek-flash"]
        assert settings["ui"]["pinnedModels"] == ["deepseek-flash", "ChatGPT 5.6 sol"]
        assert settings["ui"]["theme"] == "dark"
        assert settings["wangh"] == {"custom_modes": ["keep"]}
        settings["ui"]["models"] = ["ChatGPT 5.6 sol"]
        settings["ui"]["pinnedModels"] = []
        updated = Users.update_user_settings_by_id("member", settings, db=db)
        assert users._initialize_model_preferences(SimpleNamespace(), updated, db).settings.ui == settings["ui"]
        stale = asyncio.run(users.update_user_settings_by_session_user(
            SimpleNamespace(), UserSettings(ui={"modelPreferencesVersion": "0.6.1", "models": ["retired"], "pinnedModels": ["retired"]}),
            updated, db,
        ))
        assert stale.ui["modelPreferencesVersion"] == "0.6.2"
        assert stale.ui["models"] == ["ChatGPT 5.6 sol"]
        assert stale.ui["pinnedModels"] == []
    engine.dispose()
