"""Per-account default subagent model and thinking level."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from open_webui.models.users import User, UserModel, Users
from open_webui.routers import agents


def flash():
    return {"id": "Managed Flash", "name": "Managed Flash"}


def claude():
    return {"id": "claude-sonnet-5-5", "name": "Claude Sonnet 5.5"}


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
                    settings={"ui": {"theme": "dark"}, "wangh": {"reasoning_efforts": {"m": "high"}}}))
    db.commit()
    real = Users.update_wangh_subagent_model_by_id
    monkeypatch.setattr(Users, "update_wangh_subagent_model_by_id",
                        lambda user_id, model, effort: real(user_id, model, effort, db=db))
    grants = {"member": [("deepseek-flash", "Managed Flash", flash()), ("claude-sonnet-5-5", "claude-sonnet-5-5", claude())],
              "other": [("deepseek-flash", "Managed Flash", flash())]}
    monkeypatch.setattr(agents, "authorized_subagent_child_models", lambda _request, user: grants[user.id])
    users = {user_id: UserModel.model_validate(db.get(User, user_id)) for user_id in ("member", "other")}
    yield db, users, grants
    db.close()
    engine.dispose()


def put(user, **body):
    return asyncio.run(agents.update_subagent_model(SimpleNamespace(), agents.SubagentModelPreference(**body), user))


def test_saved_preference_is_per_account_and_keeps_other_settings(accounts):
    db, users, _grants = accounts
    saved = put(users["member"], model="claude-sonnet-5-5", reasoning_effort="xhigh")
    assert saved["model"] == "claude-sonnet-5-5"
    assert saved["reasoning_effort"] == "xhigh"
    assert saved["available"] is True
    assert [option["id"] for option in saved["options"]] == ["deepseek-flash", "claude-sonnet-5-5"]
    assert saved["options"][0]["reasoning_efforts"] == ["low", "high", "max"]
    member = db.get(User, "member").settings
    assert member["wangh"] == {"reasoning_efforts": {"m": "high"},
                               "subagent_model": {"model": "claude-sonnet-5-5", "reasoning_effort": "xhigh"}}
    assert member["ui"] == {"theme": "dark"}
    assert "subagent_model" not in db.get(User, "other").settings["wangh"]
    other = asyncio.run(agents.get_subagent_model(SimpleNamespace(), users["other"]))
    assert other["model"] is None and other["reasoning_effort"] is None


@pytest.mark.parametrize("body,detail", [
    ({"model": "claude-sonnet-5-5"}, "Subagent model is not available"),
    ({"model": "deepseek-flash", "reasoning_effort": "medium"}, "Unsupported thinking level for this model"),
    ({"reasoning_effort": "high"}, "Choose a subagent model first"),
])
def test_unauthorized_models_and_unsupported_levels_are_rejected(accounts, body, detail):
    db, users, _grants = accounts
    with pytest.raises(HTTPException) as error:
        put(users["other"], **body)
    assert error.value.status_code == 400
    assert error.value.detail == detail
    assert "subagent_model" not in db.get(User, "other").settings["wangh"]


def test_clearing_restores_the_default_and_a_revoked_model_is_reported(accounts):
    db, users, grants = accounts
    put(users["member"], model="claude-sonnet-5-5", reasoning_effort="high")
    grants["member"].pop()
    revoked = asyncio.run(agents.get_subagent_model(
        SimpleNamespace(), UserModel.model_validate(db.get(User, "member"))))
    assert revoked["model"] == "claude-sonnet-5-5"
    assert revoked["available"] is False
    cleared = put(users["member"], model=None)
    assert cleared["model"] is None and cleared["available"] is True
    assert db.get(User, "member").settings["wangh"] == {"reasoning_efforts": {"m": "high"}}
