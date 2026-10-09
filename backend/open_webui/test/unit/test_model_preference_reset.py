import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.users import (
    MODEL_PREFERENCES_VERSION,
    User,
    Users,
    UserModel,
    UserSettings,
)
from open_webui.routers import dsh_web, users


@pytest.mark.parametrize("model_key", ["models", "pinnedModels"])
@pytest.mark.parametrize("model_tab_first", [False, True])
def test_tabs_merge_model_and_personal_ui_changes(monkeypatch, model_key, model_tab_first):
    engine = create_engine("sqlite:///:memory:")
    User.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    initial_ui = {
        "modelPreferencesVersion": MODEL_PREFERENCES_VERSION,
        "models": ["old-default"], "pinnedModels": ["old-pin"],
        "modelOrder": ["old-pin", "other"], "theme": "dark",
        "imageCompression": True, "imageCompressionSize": {"width": 480, "height": 480},
    }
    with Session(engine) as db:
        db.add(User(id="member", email="member@example.test", name="Member", role="user",
                    created_at=1, updated_at=1, last_active_at=1, settings={
                        "ui": initial_ui,
                        "wangh": {"reasoning_efforts": {"model": "high"}},
                    }))
        db.commit()
        stale_tab = UserModel.model_validate(db.get(User, "member"))
        model_delta = {model_key: ["new-choice"], "modelPreferencesVersion": MODEL_PREFERENCES_VERSION}
        personal_delta = {"imageCompression": False, "imageCompressionSize": {"width": 640, "height": 640}, "theme": "light"}
        changes = [model_delta, personal_delta] if model_tab_first else [personal_delta, model_delta]
        for delta in changes:
            asyncio.run(users.update_user_settings_by_session_user(
                SimpleNamespace(), UserSettings(ui=delta), stale_tab, db,
            ))
        persisted = UserModel.model_validate(db.get(User, "member")).settings
        expected_ui = {**initial_ui, **model_delta, **personal_delta, **users.FORCED_TRUE_UI_SETTINGS}
        assert persisted.ui == expected_ui
        assert persisted.wangh == {"reasoning_efforts": {"model": "high"}}
    engine.dispose()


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


def test_new_user_defaults_follow_admin_configuration_and_permissions(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    User.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    catalog = {
        "deepseek-flash": {"id": "deepseek-flash"},
        "ChatGPT 5.6 sol": {"id": "ChatGPT 5.6 sol", "catalogModelId": "gpt-5.6-sol"},
        "gpt-image": {"id": "gpt-image", "info": {"meta": {"capabilities": {"is_image_model": True}}}},
    }
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        DEFAULT_MODELS="private-model, gpt-image",
        DEFAULT_PINNED_MODELS="private-model, gpt-5.6-sol, gpt-5.6-sol",
    ))))
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_args, **_kwargs: catalog)
    with Session(engine) as db:
        db.add(User(id="member", email="member@example.test", name="Member", role="user",
                    created_at=1, updated_at=1, last_active_at=1, settings={
                        "ui": {"theme": "dark"},
                        "wangh": {"reasoning_efforts": {"retired": "minimal"}, "custom_modes": ["keep"]},
                    }))
        db.commit()
        result = users._initialize_model_preferences(request, UserModel.model_validate(db.get(User, "member")), db)
        settings = result.settings.model_dump()
        assert settings["ui"]["models"] == ["gpt-image"]
        assert settings["ui"]["pinnedModels"] == ["ChatGPT 5.6 sol"]
        assert settings["ui"]["theme"] == "dark"
        assert settings["wangh"] == {"reasoning_efforts": {"retired": "minimal"}, "custom_modes": ["keep"]}
        settings["ui"]["models"] = ["ChatGPT 5.6 sol"]
        settings["ui"]["pinnedModels"] = []
        updated = Users.update_user_settings_by_id("member", settings, db=db)
        assert users._initialize_model_preferences(SimpleNamespace(), updated, db).settings.ui == settings["ui"]
        stale = asyncio.run(users.update_user_settings_by_session_user(
            SimpleNamespace(), UserSettings(ui={"modelPreferencesVersion": "0.6.1", "models": ["retired"], "pinnedModels": ["retired"]}),
            updated, db,
        ))
        assert stale.ui["modelPreferencesVersion"] == MODEL_PREFERENCES_VERSION
        assert stale.ui["models"] == ["ChatGPT 5.6 sol"]
        assert stale.ui["pinnedModels"] == []
    engine.dispose()


def test_initialization_preserves_existing_choices_without_a_version_marker(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    User.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    with Session(engine) as db:
        db.add(User(id="member", email="member@example.test", name="Member", role="user",
                    created_at=1, updated_at=1, last_active_at=1,
                    settings={"ui": {"models": ["personal-choice"], "pinnedModels": []}}))
        db.commit()
        result = Users.initialize_model_preferences_by_id("member", ["admin-choice"], ["admin-pin"], db=db)
        assert result.settings.ui["models"] == ["personal-choice"]
        assert result.settings.ui["pinnedModels"] == []
    engine.dispose()


def test_release_migrates_only_exact_legacy_default_pairs(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    User.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    base = {
        "email": "member@example.test",
        "name": "Member",
        "role": "user",
        "created_at": 1,
        "updated_at": 1,
        "last_active_at": 1,
    }
    with Session(engine) as db:
        db.add_all(
            [
                User(
                    id="legacy",
                    **base,
                    settings={
                        "ui": {
                            "modelPreferencesVersion": "0.6.2",
                            "models": ["deepseek-flash"],
                            "pinnedModels": [
                                "deepseek-flash",
                                "gpt-6-astra",
                                "ChatGPT 5.6 sol",
                            ],
                        }
                    },
                ),
                User(
                    id="custom",
                    **{**base, "email": "custom@example.test"},
                    settings={
                        "ui": {
                            "modelPreferencesVersion": "0.6.2",
                            "models": ["deepseek-flash"],
                            "pinnedModels": ["gpt-6-astra"],
                        }
                    },
                ),
            ]
        )
        db.commit()

        legacy = Users.initialize_model_preferences_by_id(
            "legacy",
            ["deepseek-flash"],
            ["deepseek-flash", "gpt-6-astra", "gpt-6-sol"],
            db=db,
        )
        custom = Users.initialize_model_preferences_by_id(
            "custom",
            ["deepseek-flash"],
            ["deepseek-flash", "gpt-6-astra", "gpt-6-sol"],
            db=db,
        )

        assert legacy.settings.ui["models"] == ["deepseek-flash"]
        assert legacy.settings.ui["pinnedModels"] == [
            "deepseek-flash",
            "gpt-6-astra",
            "gpt-6-sol",
        ]
        assert custom.settings.ui["models"] == ["deepseek-flash"]
        assert custom.settings.ui["pinnedModels"] == ["gpt-6-astra"]
        assert custom.settings.ui["modelPreferencesVersion"] == MODEL_PREFERENCES_VERSION
    engine.dispose()


def test_image_resolution_memory_preserves_other_preferences_and_users(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    User.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    with Session(engine) as db:
        for user_id in ("member", "other"):
            db.add(User(id=user_id, email=f"{user_id}@example.test", name=user_id, role="user",
                        created_at=1, updated_at=1, last_active_at=1, settings={
                            "ui": {"theme": "dark"}, "wangh": {"reasoning_efforts": {"model": "high"}},
                        }))
        db.commit()
        saved = Users.update_wangh_image_resolution_by_id("member", "2K", db=db)
        assert saved.settings.ui == {"theme": "dark"}
        assert saved.settings.wangh == {"reasoning_efforts": {"model": "high"}, "image_resolution": "2K"}
        assert db.get(User, "other").settings["wangh"] == {"reasoning_efforts": {"model": "high"}}
    engine.dispose()
