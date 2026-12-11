"""Per-account model and default resolution for the agent image tool."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from open_webui.models.users import User, UserModel, Users
from open_webui.routers import agents, dsh_web


def image(model_id, resolutions=("1K",), **extra):
    capabilities = {"is_image_model": True, "image_resolutions": list(resolutions)}
    return {"id": model_id, "name": model_id.upper(), "info": {"meta": {"capabilities": capabilities}}, **extra}


@pytest.fixture
def accounts(monkeypatch):
    # The route writes from a worker thread; share the one in-memory connection.
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    User.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    db = Session(engine)
    for user_id in ("member", "other"):
        db.add(User(id=user_id, email=f"{user_id}@example.test", name=user_id, role="user",
                    created_at=1, updated_at=1, last_active_at=1,
                    settings={"ui": {"theme": "dark", "imageToolModel": "gpt-image-2.6-flare"},
                              "wangh": {"image_resolution": "2K"}}))
    db.commit()
    real = Users.update_wangh_image_tool_by_id
    monkeypatch.setattr(Users, "update_wangh_image_tool_by_id",
                        lambda user_id, model, resolution: real(user_id, model, resolution, db=db))
    catalogs = {
        "member": {
            "gpt-6.1-sol": {"id": "gpt-6.1-sol", "name": "Sol"},
            "gpt-image-2.5-flare": image("gpt-image-2.5-flare", ("1K", "2K", "4K")),
            "gpt-image-2.6-flare": image("gpt-image-2.6-flare", ("1K", "2K")),
        },
        "other": {"gpt-image-2.5-flare": image("gpt-image-2.5-flare", ("1K", "2K", "4K"))},
    }
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda _request, user: catalogs[user.id])
    users = {user_id: UserModel.model_validate(db.get(User, user_id)) for user_id in ("member", "other")}
    yield db, users, catalogs
    db.close()
    engine.dispose()


def get(user):
    return asyncio.run(agents.get_image_tool_settings(SimpleNamespace(), user))


def put(user, **body):
    return asyncio.run(agents.update_image_tool_settings(SimpleNamespace(), agents.ImageToolPreference(**body), user))


def test_lists_only_authorized_image_models_and_reads_the_earlier_ui_key(accounts):
    _db, users, _catalogs = accounts
    current = get(users["member"])
    assert current["model"] == "gpt-image-2.6-flare"
    # The chat image clarity memory is a different preference.
    assert current["resolution"] == "1K"
    assert current["available"] is True
    assert current["default_model"] == "gpt-image-2.5-flare"
    assert current["options"] == [
        {"id": "gpt-image-2.5-flare", "name": "GPT-IMAGE-2.5-FLARE", "resolutions": ["1K", "2K", "4K"]},
        {"id": "gpt-image-2.6-flare", "name": "GPT-IMAGE-2.6-FLARE", "resolutions": ["1K", "2K"]},
    ]
    other = get(users["other"])
    assert other["model"] == "gpt-image-2.6-flare"
    assert other["available"] is False
    assert other["default_model"] == "gpt-image-2.5-flare"


def test_saving_is_per_account_and_replaces_the_ui_key(accounts):
    db, users, _catalogs = accounts
    saved = put(users["member"], model="gpt-image-2.5-flare", resolution="4K")
    assert (saved["model"], saved["resolution"], saved["available"]) == ("gpt-image-2.5-flare", "4K", True)
    member = db.get(User, "member").settings
    assert member["wangh"] == {"image_resolution": "2K", "image_tool": {"model": "gpt-image-2.5-flare", "resolution": "4K"}}
    assert member["ui"] == {"theme": "dark"}
    assert "image_tool" not in db.get(User, "other").settings["wangh"]
    cleared = put(UserModel.model_validate(db.get(User, "member")), model=None, resolution="2K")
    assert (cleared["model"], cleared["resolution"], cleared["default_model"]) == (None, "2K", "gpt-image-2.5-flare")
    assert db.get(User, "member").settings["wangh"]["image_tool"] == {"resolution": "2K"}


@pytest.mark.parametrize("body,detail", [
    ({"model": "gpt-image-2.6-flare"}, "Image model is not available"),
    ({"model": "gpt-6.1-sol"}, "Image model is not available"),
    ({"model": None, "resolution": "8K"}, "Image resolution must be 1K, 2K or 4K"),
    ({"model": "gpt-image-2.5-flare", "resolution": "2k"}, "Image resolution must be 1K, 2K or 4K"),
])
def test_unauthorized_models_and_invalid_resolutions_are_rejected(accounts, body, detail):
    db, users, _catalogs = accounts
    with pytest.raises(HTTPException) as error:
        put(users["other"], **body)
    assert error.value.status_code == 400
    assert error.value.detail == detail
    assert "image_tool" not in db.get(User, "other").settings["wangh"]


def test_resolution_is_clamped_to_the_chosen_models_supported_values(accounts):
    db, users, _catalogs = accounts
    assert put(users["member"], model="gpt-image-2.6-flare", resolution="4K")["resolution"] == "2K"
    assert db.get(User, "member").settings["wangh"]["image_tool"]["resolution"] == "2K"
    assert put(users["member"], model="gpt-image-2.6-flare", resolution="2K")["resolution"] == "2K"


def test_a_revoked_saved_model_is_reported(accounts):
    db, users, catalogs = accounts
    put(users["member"], model="gpt-image-2.6-flare", resolution="2K")
    catalogs["member"].pop("gpt-image-2.6-flare")
    revoked = get(UserModel.model_validate(db.get(User, "member")))
    assert (revoked["model"], revoked["available"], revoked["default_model"]) == (
        "gpt-image-2.6-flare", False, "gpt-image-2.5-flare")


def test_removed_model_keeps_preference_but_falls_back(accounts):
    _db, users, catalogs = accounts
    catalogs["member"]["gpt-image-2.5-sunburst"] = image("gpt-image-2.5-sunburst")
    users["member"].settings.ui["imageToolModel"] = "gpt-image-2.5-sunburst"
    result = get(users["member"])
    assert result["model"] == "gpt-image-2.5-sunburst"
    assert result["available"] is False
    assert result["default_model"] == "gpt-image-2.5-flare"
    assert "gpt-image-2.5-sunburst" not in [item["id"] for item in result["options"]]


@pytest.mark.parametrize("model_id", ["nano-banana-2.1", "nano-banana-3"])
def test_nano_and_catalog_alias_are_offered(accounts, model_id):
    _db, users, catalogs = accounts
    catalogs["member"][model_id] = image(model_id, ("1K", "2K", "4K"))
    result = get(users["member"])
    assert next(item for item in result["options"] if item["id"] == model_id)["resolutions"] == ["1K", "2K", "4K"]
