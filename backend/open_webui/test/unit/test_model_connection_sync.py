from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.models import Model, ModelForm
from open_webui.utils.model_connection_sync import prepare_model_connection_name, sync_connection_model_names
from open_webui.utils.provider_models import build_connection_model_entries


@pytest.mark.parametrize("tags", [None, [], [{"name": "Default"}]])
def test_new_model_edit_initializes_group_from_connection(tags):
    configs = {"0": {"api_type": "anthropic", "models": [{
        "id": "claude-opus-5-5", "catalogProvider": "anthropic",
    }]}}
    edited = ModelForm(id="claude-opus-5-5", name="claude-opus-5-5", meta={"tags": tags}, params={})
    assert prepare_model_connection_name(configs, edited, groups=[{"name": "Claude"}]) is None
    assert edited.meta.model_dump()["tags"] == [{"name": "Claude"}]
    assert edited.meta.model_dump()["catalogProvider"] == "anthropic"


def test_model_edit_preserves_custom_group_and_keeps_image_default():
    configs = {"0": {"models": [
        {"id": "claude-opus-5-5", "catalogProvider": "anthropic"},
        {"id": "gpt-image-2.5", "catalogProvider": "openai"},
    ]}}
    for model_id, tags, expected in [
        ("claude-opus-5-5", [{"name": "Research"}], "Research"),
        ("gpt-image-2.5", [], "Image"),
    ]:
        edited = ModelForm(id=model_id, name=model_id, meta={"tags": tags}, params={})
        prepare_model_connection_name(configs, edited)
        assert edited.meta.model_dump()["tags"] == [{"name": expected}]


@pytest.mark.asyncio
async def test_unmanaged_catalog_models_already_have_the_provider_group(monkeypatch):
    from open_webui.utils import models as model_utils

    source = [{"id": "claude-opus-5-5", "catalogProvider": "anthropic"},
              {"id": "gpt-image-2.5", "catalogProvider": "openai"}]

    async def fetch(*args):
        return source

    monkeypatch.setattr(model_utils, "fetch_openai_models", fetch)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        ENABLE_OPENAI_API=True, MODEL_GROUPS=[{"name": "Claude"}],
    ))))
    models = await model_utils.get_all_base_models(request)
    assert [model["meta"]["tags"] for model in models] == [[{"name": "Claude"}], [{"name": "Image"}]]
    assert all("meta" not in model for model in source)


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


def test_provider_selection_syncs_group_and_preserves_image_group_and_custom_icons(monkeypatch, tmp_path):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = create_engine(f"sqlite:///{tmp_path / 'provider-groups.db'}")
    Model.__table__.create(engine)
    before = {"0": {"api_type": "responses", "models": {"grok-4.7": {"catalogProvider": "openai"}}}}
    after = {"0": {"api_type": "responses", "models": {"grok-4.7": {"catalogProvider": "xai"}}},
             "1": {"api_type": "image", "models": {"gpt-image-2.5": {"catalogProvider": "openai"}}}}
    groups = [{"name": "Openai", "icon_url": "/custom/openai.png"}, {"name": "xAI", "icon_url": "/custom/xai.png"}]
    with Session(engine) as db:
        for model_id in ("grok-4.7", "gpt-image-2.5"):
            db.add(Model(id=model_id, name=model_id, user_id="owner", meta={"tags": [{"name": "Openai"}]},
                         params={"temperature": 0.4}, is_active=True, created_at=1, updated_at=1))
        db.commit()
        assert sync_connection_model_names(before, after, groups=groups, db=db) == 2
        assert db.get(Model, "grok-4.7").meta["tags"] == [{"name": "xAI"}]
        assert db.get(Model, "grok-4.7").meta["catalogProvider"] == "xai"
        assert db.get(Model, "gpt-image-2.5").meta["tags"] == [{"name": "Image"}]
        assert db.get(Model, "gpt-image-2.5").params == {"temperature": 0.4}
        assert sync_connection_model_names(after, after, groups=groups, db=db) == 0
        row = db.get(Model, "grok-4.7")
        row.meta = {**row.meta, "tags": [{"name": "Research"}]}
        db.commit()
        assert sync_connection_model_names(after, after, groups=groups, db=db) == 0
        assert row.meta["tags"] == [{"name": "Research"}]
    assert groups[1]["icon_url"] == "/custom/xai.png"
    engine.dispose()


@pytest.mark.parametrize("api_type", ["openai", "responses", "anthropic", "gemini"])
@pytest.mark.parametrize("provider,expected", [
    ("anthropic", "Anthropic"), ("google", "Google"), ("moonshotai", "Moonshot AI"),
])
def test_all_chat_formats_default_to_selected_provider(api_type, provider, expected):
    configs = {"0": {"api_type": api_type, "models": [{"id": "native", "catalogProvider": provider}]}}
    edited = ModelForm(id="native", name="native", meta={}, params={})
    prepare_model_connection_name(configs, edited)
    assert edited.meta.model_dump()["tags"] == [{"name": expected}]


@pytest.mark.parametrize("provider", ["", "openai", "google", "xai"])
def test_image_model_edit_uses_image_group_even_with_custom_name_or_previous_group(provider):
    configs = {"0": {"api_type": "image", "models": [{"id": "custom-painter", "catalogProvider": provider}]}}
    edited = ModelForm(id="custom-painter", name="custom-painter", meta={
        "tags": [{"name": "Google"}, {"name": "Lab"}], "profile_image_url": "/custom.png",
    }, params={"temperature": 0.4})
    prepare_model_connection_name(configs, edited)
    assert edited.meta.model_dump()["tags"] == [{"name": "Image"}, {"name": "Lab"}]
    assert edited.meta.model_dump()["profile_image_url"] == "/custom.png"


def test_connection_format_change_and_provider_clear_update_default_group(monkeypatch, tmp_path):
    engine, _ = _model_db(tmp_path, monkeypatch, "format-groups.db")
    chat = {"0": {"api_type": "openai", "models": [{"id": "custom-painter", "catalogProvider": "google"}]}}
    image = deepcopy(chat)
    image["0"]["api_type"] = "image"
    custom = {"0": {"api_type": "openai", "models": [{"id": "custom-painter"}]}}
    with Session(engine) as db:
        db.add(_row("custom-painter", meta={"catalogModelId": "custom-painter", "catalogProvider": "google",
                                           "tags": [{"name": "Google"}, {"name": "Lab"}]}))
        db.commit()
        for before, after, expected in [(chat, image, "Image"), (image, chat, "Google"), (chat, custom, "Default")]:
            sync_connection_model_names(before, after, db=db)
            row = db.get(Model, "custom-painter")
            assert row.meta["tags"] == [{"name": expected}, {"name": "Lab"}]
            assert row.user_id == "owner" and row.is_active is True
            assert sync_connection_model_names(after, after, db=db) == 0
        assert "catalogProvider" not in row.meta
    engine.dispose()


@pytest.mark.parametrize("stale_group", ["OpenAI", "Video", "视频", "Image"])
def test_sync_repairs_stale_group_for_doubao_namespace(monkeypatch, tmp_path, stale_group):
    engine, _ = _model_db(tmp_path, monkeypatch, f"doubao-group-{stale_group}.db")
    config = {"0": {"api_type": "openai", "models": [{
        "id": "doubao-seed-2.1-pro", "catalogProvider": "openai",
    }]}}
    with Session(engine) as db:
        db.add(_row("doubao-seed-2.1-pro", meta={
            "catalogModelId": "doubao-seed-2.1-pro", "catalogProvider": "openai",
            "tags": [{"name": stale_group}],
        }))
        db.commit()
        assert sync_connection_model_names(config, config, db=db) == 1
        row = db.get(Model, "doubao-seed-2.1-pro")
        assert row.meta["catalogProvider"] == "doubao"
        assert row.meta["tags"] == [{"name": "ByteDance"}]
    engine.dispose()


def _model_db(tmp_path, monkeypatch, name):
    from open_webui.models.access_grants import AccessGrant

    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = create_engine(f"sqlite:///{tmp_path / name}")
    Model.__table__.create(engine)
    AccessGrant.__table__.create(engine)
    return engine, AccessGrant


def _row(model_id, **kwargs):
    return Model(id=model_id, name=kwargs.pop("name", model_id), user_id="owner", meta=kwargs.pop("meta", {}),
                 params={}, is_active=kwargs.pop("is_active", True), created_at=1, updated_at=1, **kwargs)


def test_model_removed_from_connection_deletes_its_definition_and_grants(monkeypatch, tmp_path):
    engine, AccessGrant = _model_db(tmp_path, monkeypatch, "removed.db")
    before = {"0": {"api_type": "openai", "models": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro"}]}}
    after = {"0": {"api_type": "openai", "models": [{"id": "deepseek-flash"}]}}
    with Session(engine) as db:
        db.add_all([
            _row("deepseek-flash"), _row("deepseek-v4-pro", is_active=False),
            _row("Deepseek v4 pro", base_model_id="deepseek-v4-pro"),
            AccessGrant(id="g1", resource_type="model", resource_id="deepseek-v4-pro",
                        principal_type="user", principal_id="*", permission="read", created_at=1),
            AccessGrant(id="g2", resource_type="model", resource_id="deepseek-flash",
                        principal_type="user", principal_id="*", permission="read", created_at=1),
        ])
        db.commit()
        sync_connection_model_names(before, after, db=db)
        assert db.get(Model, "deepseek-v4-pro") is None
        assert db.get(Model, "deepseek-flash") is not None
        # A preset on the removed model keeps its prompt but leaves the picker.
        assert db.get(Model, "Deepseek v4 pro").is_active is False
        assert [g.id for g in db.query(AccessGrant).all()] == ["g2"]
        assert sync_connection_model_names(after, after, db=db) == 0
    engine.dispose()


def test_emptying_a_model_list_or_moving_a_model_keeps_its_definition(monkeypatch, tmp_path):
    engine, _ = _model_db(tmp_path, monkeypatch, "kept.db")
    before = {"0": {"api_type": "openai", "models": [{"id": "gpt-6-sol"}]},
              "1": {"api_type": "openai", "models": [{"id": "kimi-k3"}]}}
    # An empty list serves the provider's whole directory; kimi-k3 moved connections.
    after = {"0": {"api_type": "openai", "models": []},
             "1": {"api_type": "openai", "models": [{"id": "glm-5.3"}]},
             "2": {"api_type": "openai", "models": [{"id": "kimi-k3"}]}}
    with Session(engine) as db:
        db.add_all([_row("gpt-6-sol"), _row("kimi-k3"), _row("pipe-model")])
        db.commit()
        sync_connection_model_names(before, after, db=db)
        assert {m.id for m in db.query(Model).all()} == {"gpt-6-sol", "kimi-k3", "pipe-model"}
    engine.dispose()


def test_deleting_connection_after_index_compaction_removes_its_models(monkeypatch, tmp_path):
    engine, _ = _model_db(tmp_path, monkeypatch, "deleted-connection-compacted.db")
    before = {
        "0": {"api_type": "openai", "models": [{"id": "old-connection-model"}]},
        "1": {"api_type": "openai"},
    }
    after = {"0": {"api_type": "openai"}}
    previous_urls = ["https://removed.example/v1", "https://kept.example/v1"]
    urls = ["https://kept.example/v1"]
    with Session(engine) as db:
        db.add(_row("old-connection-model", meta={"catalogModelId": "old-connection-model"}))
        db.commit()
        assert sync_connection_model_names(
            before, after, previous_urls=previous_urls, urls=urls, db=db
        ) == 1
        assert db.get(Model, "old-connection-model") is None
    engine.dispose()
