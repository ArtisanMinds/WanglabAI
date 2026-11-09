import asyncio
from types import SimpleNamespace

import pytest

from open_webui.models.models import ModelModel
from open_webui.routers import dsh_web, openai
from open_webui.utils import models as model_utils


@pytest.fixture(autouse=True)
def _isolate_model_directory(monkeypatch):
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [])
    monkeypatch.setattr(model_utils.Models, "get_models_by_ids", lambda _ids: [])
    monkeypatch.setattr(
        dsh_web, "get_filtered_models", lambda models, _user: list(models)
    )


def _managed_model(model_id, *, base_model_id=None, **metadata):
    return ModelModel(
        id=model_id,
        name=model_id,
        user_id="catalog-owner",
        base_model_id=base_model_id,
        params={},
        meta={
            "capabilities": {"vision": True, "is_image_model": False},
            **metadata,
        },
        is_active=True,
        created_at=1,
        updated_at=1,
    )


def _request(entries, *, models=None, api_type="openai"):
    return SimpleNamespace(
        state=SimpleNamespace(),
        app=SimpleNamespace(
            state=SimpleNamespace(
                MODELS=models or {},
                BASE_MODELS=[],
                config=SimpleNamespace(
                    ENABLE_BASE_MODELS_CACHE=False,
                    OPENAI_API_BASE_URLS=["https://provider.test/v1"],
                    OPENAI_API_CONFIGS={
                        "0": {
                            "enable": True,
                            "api_type": api_type,
                            "models": entries,
                        }
                    },
                    DEFAULT_MODEL_METADATA={},
                    DEFAULT_MODELS=None,
                ),
            )
        ),
    )


def test_image_connection_marks_arbitrary_model_as_image(monkeypatch):
    async def base_models(*_args, **_kwargs):
        return [{"id": "custom-painter", "api_type": "image", "catalogModelId": "custom-painter"}]

    monkeypatch.setattr(model_utils, "get_all_base_models", base_models)
    model = asyncio.run(model_utils.get_all_models(_request(["custom-painter"], api_type="image")))[0]
    assert model["info"]["meta"]["capabilities"]["is_image_model"] is True
    assert model["info"]["meta"]["capabilities"]["output_text"] is False
    assert model_utils.with_default_model_group(model["info"]["meta"], model_id=model["id"], provider="")["tags"][0]["name"] == "Image"


@pytest.mark.parametrize("provider", ["", "openai", "google", "xai"])
def test_image_connection_group_matches_in_base_and_managed_catalog(monkeypatch, provider):
    async def fetch(*_args, **_kwargs):
        return [{"id": "custom-painter", "api_type": "image", "catalogProvider": provider,
                 "meta": {"tags": [{"name": "Google"}]}}]

    monkeypatch.setattr(model_utils, "fetch_openai_models", fetch)
    request = _request([{"id": "custom-painter", "catalogProvider": provider}], api_type="image")
    request.app.state.config.ENABLE_OPENAI_API = True
    base = asyncio.run(model_utils.get_all_base_models(request))[0]
    assert base["meta"]["tags"] == [{"name": "Image"}]
    managed = _managed_model("custom-painter", tags=[{"name": "Google"}])
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [managed])
    model = asyncio.run(model_utils.get_all_models(request))[0]
    assert model["info"]["meta"]["tags"] == [{"name": "Image"}]
    assert model["info"]["meta"]["capabilities"]["is_image_model"] is True
    assert model["catalogProvider"] == provider


def test_configured_provider_reaches_both_connection_model_endpoints():
    request = _request([{"id": "kimi-k3.1-pro", "catalogProvider": "moonshotai"}])
    request.app.state.config.OPENAI_API_KEYS = ["key"]
    request.app.state.config.ENABLE_OPENAI_API = True
    user = SimpleNamespace(role="admin")
    responses = asyncio.run(openai.get_all_models_responses(request, user))
    direct = asyncio.run(openai.get_models(request, url_idx=0, user=user))
    assert responses[0]["data"][0]["catalogProvider"] == "moonshotai"
    assert direct["data"][0]["catalogProvider"] == "moonshotai"


_PREFIX_ALIASES = [
    ("gpt-4o-mini", "ChatGPT 4o mini", "ChatGPT 4o"),
    ("glm-5.3", "GLM 5.3", "GLM 5"),
    ("gemini-3.8-flash", "Gemini 3.8 flash", "Gemini 3.8"),
]


@pytest.mark.parametrize("native_id,display_name,retired_name", _PREFIX_ALIASES)
def test_configured_model_is_not_replaced_by_a_prefix_alias(
    monkeypatch, native_id, display_name, retired_name
):
    rows = [_managed_model(retired_name), _managed_model(display_name)]
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: rows)

    async def base_models(*_args, **_kwargs):
        return [
            {
                "id": native_id,
                "name": display_name,
                "urlIdx": 0,
                "api_type": "openai",
                "catalogModelId": native_id,
            }
        ]

    monkeypatch.setattr(model_utils, "get_all_base_models", base_models)
    request = _request([{"id": native_id, "name": display_name}])

    models = asyncio.run(model_utils.get_all_models(request))
    retired = next(model for model in models if model["id"] == retired_name)
    assert "urlIdx" not in retired
    assert "catalogModelId" not in retired

    authorized = dsh_web._authorized_model_catalog(
        request, SimpleNamespace(id="user-a")
    )
    assert list(authorized) == [display_name]
    assert authorized[display_name]["catalogModelId"] == native_id
    assert (
        dsh_web._initial_authorized_model_id(request, authorized, display_name)
        == display_name
    )
    assert dsh_web._initial_authorized_model_id(request, authorized, retired_name) == ""


@pytest.mark.parametrize("native_id,display_name,retired_name", _PREFIX_ALIASES)
def test_cached_native_annotation_cannot_authorize_a_retired_alias(
    monkeypatch, native_id, display_name, retired_name
):
    models = {
        name: {
            "id": name,
            "name": name,
            "urlIdx": 0,
            "catalogModelId": native_id,
            "info": _managed_model(name).model_dump(),
        }
        for name in (retired_name, display_name)
    }
    request = _request([{"id": native_id, "name": display_name}], models=models)
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [
        _managed_model(retired_name), _managed_model(display_name),
    ])

    authorized = dsh_web._authorized_model_catalog(
        request, SimpleNamespace(id="user-a")
    )

    assert list(authorized) == [display_name]


@pytest.mark.parametrize("managed_id", ["ChatGPT 4o mini", "gpt-4o-mini"])
def test_provider_only_row_does_not_hide_its_persisted_admin_model(
    monkeypatch, managed_id
):
    native_id = "gpt-4o-mini"
    display_name = "ChatGPT 4o mini"
    request = _request(
        [{"id": native_id, "name": display_name}],
        models={
            native_id: {
                "id": native_id,
                "name": display_name,
                "urlIdx": 0,
                "info": {"meta": {"capabilities": {"vision": True}}},
            }
        },
    )
    loaded_ids = []

    def load_rows():
        loaded_ids.append(managed_id)
        return [_managed_model(managed_id)]

    monkeypatch.setattr(model_utils.Models, "get_all_models", load_rows)

    authorized = dsh_web._authorized_model_catalog(
        request, SimpleNamespace(id="user-a")
    )

    assert loaded_ids == [managed_id]
    assert list(authorized) == [managed_id]
    assert authorized[managed_id]["catalogModelId"] == native_id


@pytest.mark.parametrize("explicit_base", [False, True])
def test_configured_alias_keeps_routing_metadata_without_provider_discovery(
    monkeypatch, explicit_base
):
    native_id = "gpt-4o-mini"
    display_name = "ChatGPT 4o mini"
    model_id = "Research assistant" if explicit_base else display_name
    row = _managed_model(model_id, base_model_id=native_id if explicit_base else None)
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [row])

    async def no_provider_models(*_args, **_kwargs):
        return []

    monkeypatch.setattr(model_utils, "get_all_base_models", no_provider_models)
    request = _request(
        [
            {
                "id": native_id,
                "name": display_name,
                "catalogProvider": "openai",
                "contextWindow": 128000,
                "maxTokens": 16384,
            }
        ]
    )

    models = asyncio.run(model_utils.get_all_models(request))

    assert len(models) == 1
    assert models[0]["id"] == model_id
    assert models[0]["urlIdx"] == 0
    assert models[0]["catalogModelId"] == native_id
    assert models[0]["catalogProvider"] == "openai"
    assert models[0]["contextWindow"] == 128000
    assert models[0]["maxTokens"] == 16384
    assert list(dsh_web._managed_model_catalog(request)) == [model_id]


@pytest.mark.parametrize("field", ["base_model_id", "catalogModelId"])
def test_dsh_honors_an_explicit_persisted_native_mapping(monkeypatch, field):
    native_id = "gpt-4o-mini"
    model_id = "Research assistant"
    row = _managed_model(model_id, **{field: native_id})
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [row])
    request = _request(
        [{"id": native_id, "name": "ChatGPT 4o mini"}],
        models={model_id: {"id": model_id, "name": model_id, "info": row.model_dump()}},
    )

    catalog = dsh_web._managed_model_catalog(request)

    assert list(catalog) == [model_id]
    assert catalog[model_id]["catalogModelId"] == native_id


def test_connection_rename_refreshes_resident_catalog_and_preserves_managed_id(monkeypatch):
    row = _managed_model("Original", catalogModelId="native")
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [row])
    request = _request([{"id": "native", "name": "Original", "catalogProvider": "openai"}])
    first = dsh_web._managed_model_catalog(request)
    assert first["Original"]["name"] == "Original"
    request.app.state.config.OPENAI_API_CONFIGS["0"]["models"][0]["name"] = "Renamed"
    next_request = SimpleNamespace(app=request.app, state=SimpleNamespace())
    refreshed = dsh_web._managed_model_catalog(next_request)
    assert list(refreshed) == ["Original"]
    assert refreshed["Original"]["name"] == "Renamed"
    assert refreshed["Original"]["catalogModelId"] == "native"


def test_current_connection_replaces_stale_native_identity_and_limits(monkeypatch):
    model_id = "Selected model"
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [_managed_model(model_id)])
    request = _request(
        [
            {
                "id": "gpt-6-astra",
                "name": model_id,
                "provider_family": "openai",
                "catalogProvider": "openai",
                "contextWindow": 256000,
                "maxTokens": 32768,
            }
        ],
        api_type="responses",
        models={
            model_id: {
                "id": model_id,
                "name": model_id,
                "urlIdx": 0,
                "api_type": "openai",
                "provider_family": "zai",
                "catalogProvider": "zai",
                "catalogModelId": "glm-5.3",
                "contextWindow": 64000,
                "maxTokens": 4096,
                "info": _managed_model(model_id).model_dump(),
            }
        },
    )

    model = dsh_web._managed_model_catalog(request)[model_id]

    assert model["api_type"] == "responses"
    assert model["catalogModelId"] == "gpt-6-astra"
    assert model["provider_family"] == "openai"
    assert model["catalogProvider"] == "openai"
    assert model["contextWindow"] == 256000
    assert model["maxTokens"] == 32768


def test_dsh_excludes_a_model_disabled_in_its_persisted_info(monkeypatch):
    row = _managed_model("gpt-4o-mini")
    row.is_active = False
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [row])
    request = _request(
        [{"id": row.id}],
        models={row.id: {"id": row.id, "name": row.name, "info": row.model_dump()}},
    )

    assert dsh_web._managed_model_catalog(request) == {}


def test_drawing_choices_are_visible_without_becoming_dsh_runtime_routes(monkeypatch):
    rows = [
        _managed_model("text"),
        _managed_model("drawing", capabilities={"is_image_model": True}),
        _managed_model("private-drawing", capabilities={"is_image_model": True}),
        _managed_model("hidden-drawing", hidden=True, capabilities={"is_image_model": True}),
    ]
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: rows)
    request = _request(
        [{"id": row.id} for row in rows],
        models={row.id: {"id": row.id, "info": row.model_dump()} for row in rows},
    )
    monkeypatch.setattr(
        dsh_web,
        "get_filtered_models",
        lambda models, _user: [model for model in models if model["id"] != "private-drawing"],
    )
    user = SimpleNamespace(id="user-a")

    assert list(dsh_web._authorized_model_catalog(request, user, include_images=False)) == ["text"]
    assert list(dsh_web._authorized_model_catalog(request, user, include_images=True)) == [
        "text", "drawing"
    ]
    assert list(dsh_web._authorized_model_catalog(request, user, include_images=False)) == ["text"]


def test_saved_native_modalities_win_over_a_stale_display_alias(monkeypatch):
    native = _managed_model("deepseek-flash", capabilities={"text": True, "vision": True})
    alias = _managed_model("Deepseek v4 flash", base_model_id=native.id, capabilities={"vision": False})
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: [alias, native])
    request = _request([{"id": native.id, "name": "Deepseek flash", "catalogProvider": "deepseek"}], models={
        alias.id: {"id": alias.id, "info": alias.model_dump()},
    })
    catalog = dsh_web._managed_model_catalog(request)
    assert list(catalog) == [native.id]
    assert dsh_web._load_authorized_model(request, SimpleNamespace(id="member"), native.id) is catalog[native.id]
    assert dsh_web._managed_catalog_profile(native.id, catalog[native.id])["models"][0]["input"] == ["text", "image"]


def test_hiding_the_native_model_does_not_expose_its_old_alias(monkeypatch):
    rows = [
        _managed_model("deepseek-flash", hidden=True),
        _managed_model("Deepseek v4 flash", base_model_id="deepseek-flash"),
    ]
    monkeypatch.setattr(model_utils.Models, "get_all_models", lambda: rows)
    request = _request([{"id": "deepseek-flash", "catalogProvider": "deepseek"}])
    assert dsh_web._authorized_model_catalog(request, SimpleNamespace(id="member")) == {}


@pytest.mark.parametrize("use_default", [False, True])
def test_draft_initial_model_resolves_a_native_id_before_browser_discovery(use_default):
    request = _request([])
    authorized = {
        "ChatGPT 5.5": {"catalogModelId": "gpt-5.5"},
        "ChatGPT 4o mini": {"catalogModelId": "gpt-4o-mini"},
    }
    requested = "" if use_default else "gpt-4o-mini"
    if use_default:
        request.app.state.config.DEFAULT_MODELS = "gpt-4o-mini"

    assert (
        dsh_web._initial_authorized_model_id(request, authorized, requested)
        == "ChatGPT 4o mini"
    )


def test_draft_initial_model_rejects_an_ambiguous_native_id():
    request = _request([])
    authorized = {
        "First alias": {"catalogModelId": "native-id"},
        "Second alias": {"catalogModelId": "native-id"},
    }

    assert dsh_web._initial_authorized_model_id(request, authorized, "native-id") == ""
    assert (
        dsh_web._initial_authorized_model_id(request, authorized, "Second alias")
        == "Second alias"
    )
