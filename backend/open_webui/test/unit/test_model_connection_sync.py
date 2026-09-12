from copy import deepcopy

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.models import Model, ModelForm
from open_webui.utils.model_connection_sync import prepare_model_connection_name, sync_connection_model_names
from open_webui.utils.provider_models import build_connection_model_entries


def form(name="Original", **kwargs):
    return ModelForm(id="Original", name=name, meta={}, params={}, **kwargs)


@pytest.mark.parametrize("source", [
    {"models": {"native": {"name": "Original", "maxTokens": 4096, "custom": {"retain": True}}}},
    {"model_ids": ["Original;native"]},
])
def test_model_rename_updates_connection_without_changing_route_or_metadata(source):
    configs = {"0": {"api_type": "responses", **source}}
    unchanged = deepcopy(configs)
    edited = form("Renamed")
    result = prepare_model_connection_name(configs, edited, previous=form())
    assert configs == unchanged
    entry = build_connection_model_entries(result["0"])[0]
    assert entry["model"] == "native"
    assert entry["name"] == "Renamed"
    assert edited.id == "Original"
    assert edited.meta.model_dump()["catalogModelId"] == "native"
    if "models" in source:
        assert result["0"]["models"]["native"]["custom"] == {"retain": True}
        assert result["0"]["models"]["native"]["maxTokens"] == 4096


def test_stale_model_form_cannot_revert_an_unedited_connection_name():
    configs = {"0": {"models": {"native": {"name": "New Name"}}}}
    saved = form()
    saved.meta = saved.meta.model_copy(update={"catalogModelId": "native"})
    edited = saved.model_copy(deep=True)
    assert prepare_model_connection_name(configs, edited, previous=saved) is None
    assert edited.name == "New Name"


def test_custom_preset_keeps_its_own_display_name():
    configs = {"0": {"models": {"native": {"name": "Original"}}}}
    edited = form("My assistant", base_model_id="native")
    assert prepare_model_connection_name(configs, edited, previous=form(base_model_id="native")) is None
    assert "catalogModelId" not in edited.meta.model_dump()


def test_connection_rename_preserves_managed_identity_and_overrides(monkeypatch, tmp_path):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = create_engine(f"sqlite:///{tmp_path / 'models.db'}")
    Model.__table__.create(engine)
    before = {"0": {"api_type": "responses", "model_ids": ["Original;native"]}}
    after = {"0": {"api_type": "responses", "models": {"native": {"name": "Renamed"}}}}
    with Session(engine) as db:
        db.add_all([
            Model(id="Original", name="Original", user_id="owner", meta={"hidden": True},
                  params={"temperature": 0.4}, is_active=False, created_at=1, updated_at=1),
            Model(id="preset", name="My assistant", base_model_id="native", user_id="owner",
                  meta={}, params={}, is_active=True, created_at=1, updated_at=1),
        ])
        db.commit()
        assert sync_connection_model_names(before, after, db=db) == 1
        row = db.get(Model, "Original")
        assert row.name == "Renamed"
        assert row.meta == {"hidden": True, "catalogModelId": "native"}
        assert row.params == {"temperature": 0.4}
        assert row.user_id == "owner"
        assert row.is_active is False
        assert db.get(Model, "preset").name == "My assistant"
        assert sync_connection_model_names(after, after, db=db) == 0
    engine.dispose()
