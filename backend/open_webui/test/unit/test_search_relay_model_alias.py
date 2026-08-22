import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from open_webui.routers import agents as agents_router
from open_webui.routers import dsh_web
from open_webui.utils import harness_runtime


def _request(*, models=None, provider_models=None, connections=None):
    connections = connections or {
        1: {
            "enable": True,
            "api_type": "anthropic",
        }
    }
    max_index = max((int(index) for index in connections), default=-1)
    config = SimpleNamespace(
        OPENAI_API_BASE_URLS=[
            f"https://provider-{index}.test/v1" for index in range(max_index + 1)
        ],
        OPENAI_API_KEYS=[f"key-{index}" for index in range(max_index + 1)],
        OPENAI_API_CONFIGS={str(index): value for index, value in connections.items()},
    )
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                MODELS=models or {"managed": {"id": "managed"}},
                OPENAI_MODELS=provider_models or {},
                config=config,
            )
        )
    )


def _user():
    return SimpleNamespace(id="user-search", role="user")


def _catalog(monkeypatch, rows):
    monkeypatch.setattr(
        dsh_web,
        "_authorized_model_catalog",
        lambda _request, _user: rows,
    )


@pytest.mark.parametrize(
    ("api_type", "expected"),
    [
        ("anthropic", "anthropic-messages"),
        ("responses", "openai-responses"),
    ],
)
def test_harness_search_protocol_uses_managed_model(monkeypatch, api_type, expected):
    monkeypatch.setattr(
        harness_runtime,
        "AGENT_HARNESS_SEARCH_MODEL_ID",
        "deepseek-v4-flash",
    )
    request = _request(
        models={
            "Deepseek v4 flash": {
                "id": "Deepseek v4 flash",
                "catalogModelId": "deepseek-v4-flash",
                "api_type": api_type,
            }
        }
    )

    assert harness_runtime._search_protocol_for_request(request) == expected


@pytest.mark.asyncio
async def test_search_relay_prefers_exact_admin_id_over_catalog_alias(monkeypatch):
    request = _request()
    _catalog(
        monkeypatch,
        {
            "deepseek-v4-flash": {
                "id": "deepseek-v4-flash",
                "api_type": "anthropic",
            },
            "Deepseek managed": {
                "id": "Deepseek managed",
                "name": "deepseek-v4-flash",
                "catalogModelId": "deepseek-v4-flash",
                "api_type": "anthropic",
            },
        },
    )

    model_id, model = await agents_router._resolve_search_relay_model(
        request, _user(), "deepseek-v4-flash"
    )

    assert model_id == "deepseek-v4-flash"
    assert model["id"] == "deepseek-v4-flash"


@pytest.mark.asyncio
async def test_search_relay_resolves_catalog_model_id_to_admin_display_alias(monkeypatch):
    request = _request()
    alias = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "catalogModelId": "deepseek-v4-flash",
        "api_type": "anthropic",
    }
    _catalog(monkeypatch, {alias["id"]: alias})

    model_id, model = await agents_router._resolve_search_relay_model(
        request, _user(), "deepseek-v4-flash"
    )

    assert model_id == "Deepseek v4 flash"
    assert model is alias


@pytest.mark.asyncio
async def test_search_relay_accepts_configured_display_alias(monkeypatch):
    request = _request()
    alias = {
        "id": "managed-deepseek",
        "name": "Deepseek v4 flash",
        "api_type": "anthropic",
    }
    _catalog(monkeypatch, {alias["id"]: alias})

    model_id, model = await agents_router._resolve_search_relay_model(
        request, _user(), "Deepseek v4 flash"
    )

    assert model_id == "managed-deepseek"
    assert model["name"] == "Deepseek v4 flash"


@pytest.mark.asyncio
async def test_search_relay_rejects_model_not_in_authorized_catalog(monkeypatch):
    request = _request()
    _catalog(monkeypatch, {})

    async def refresh(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        agents_router,
        "get_all_models",
        refresh,
    )

    with pytest.raises(HTTPException) as raised:
        await agents_router._resolve_search_relay_model(
            request, _user(), "deepseek-v4-flash"
        )

    assert raised.value.status_code == 404


@pytest.mark.asyncio
async def test_search_relay_accepts_openai_responses_catalog_protocol(monkeypatch):
    request = _request()
    _catalog(
        monkeypatch,
        {
            "Deepseek v4 flash": {
                "id": "Deepseek v4 flash",
                "catalogModelId": "deepseek-v4-flash",
                "api_type": "responses",
            }
        },
    )
    monkeypatch.setattr(
        agents_router,
        "get_all_models",
        lambda *_args, **_kwargs: pytest.fail("stale refresh should not be needed"),
    )

    model_id, resolved = await agents_router._resolve_search_relay_model(
        request, _user(), "deepseek-v4-flash"
    )

    assert model_id == "Deepseek v4 flash"
    assert resolved["api_type"] == "responses"


def _disable_model_db(monkeypatch):
    monkeypatch.setattr(agents_router.Models, "get_model_by_id", lambda _model_id: None)

    async def refresh(*_args, **_kwargs):
        return None

    monkeypatch.setattr(agents_router, "get_all_models", refresh)


@pytest.mark.asyncio
async def test_anthropic_upstream_uses_authorized_alias_url_index(monkeypatch):
    _disable_model_db(monkeypatch)
    model = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "catalogModelId": "deepseek-v4-flash",
        "urlIdx": 1,
    }
    request = _request(models={model["id"]: model})

    url, key, config, upstream_model = await agents_router._anthropic_upstream(
        request, model["id"], model=model
    )

    assert url == "https://provider-1.test/v1"
    assert key == "key-1"
    assert config["api_type"] == "anthropic"
    assert upstream_model == "deepseek-v4-flash"


@pytest.mark.asyncio
async def test_anthropic_upstream_maps_display_alias_through_model_ids(monkeypatch):
    _disable_model_db(monkeypatch)
    model = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "urlIdx": 1,
    }
    request = _request(
        models={model["id"]: model},
        provider_models={model["id"]: {"urlIdx": 1}},
        connections={
            1: {
                "enable": True,
                "api_type": "anthropic",
                "model_ids": ["Deepseek v4 flash;deepseek-v4-flash"],
            }
        },
    )

    _url, _key, _config, upstream_model = await agents_router._anthropic_upstream(
        request, model["id"], model=model
    )

    assert upstream_model == "deepseek-v4-flash"


@pytest.mark.asyncio
async def test_anthropic_upstream_recovers_missing_discovery_row_from_config(monkeypatch):
    _disable_model_db(monkeypatch)
    model = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
    }
    request = _request(
        models={model["id"]: model},
        provider_models={},
        connections={
            1: {
                "enable": True,
                "api_type": "anthropic",
                "model_ids": ["Deepseek v4 flash;deepseek-v4-flash"],
            }
        },
    )

    url, _key, _config, upstream_model = await agents_router._anthropic_upstream(
        request, model["id"], model=model
    )

    assert url == "https://provider-1.test/v1"
    assert upstream_model == "deepseek-v4-flash"


@pytest.mark.asyncio
async def test_anthropic_upstream_rejects_non_anthropic_connection(monkeypatch):
    _disable_model_db(monkeypatch)
    model = {
        "id": "Deepseek v4 flash",
        "urlIdx": 1,
    }
    request = _request(
        models={model["id"]: model},
        connections={1: {"enable": True, "api_type": "responses"}},
    )

    with pytest.raises(HTTPException) as raised:
        await agents_router._anthropic_upstream(request, model["id"], model=model)

    assert raised.value.status_code == 400
    assert "non-Anthropic" in str(raised.value.detail)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("protocol", "helper", "expected_protocol", "expected_model"),
    [
        ("responses", "responses", "openai-responses", "gpt-5-mini"),
        ("gemini", "gemini", "google-generative-ai", "gemini-2.5-pro"),
        ("openai", "chat", "openai-completions", "gpt-4.1"),
    ],
)
async def test_native_relays_resolve_admin_alias_without_discovery_row(
    monkeypatch, protocol, helper, expected_protocol, expected_model
):
    """A managed display alias must not depend on the provider /models cache."""

    _disable_model_db(monkeypatch)
    display = {
        "id": f"Managed {helper}",
        "name": f"Managed {helper}",
        "urlIdx": 1,
        "api_type": protocol,
        "info": {"id": f"Managed {helper}"},
    }
    request = _request(
        models={display["id"]: display},
        provider_models={},
        connections={
            1: {
                "enable": True,
                "api_type": protocol,
                "model_ids": [f"{display['id']};{expected_model}"],
            }
        },
    )

    if helper == "responses":
        url, key, config, upstream = await agents_router._responses_upstream(
            request, SimpleNamespace(model_id=display["id"]), model=display
        )
    elif helper == "gemini":
        url, key, config, upstream = await agents_router._gemini_upstream(
            request, display["id"], model=display
        )
    else:
        url, key, config, upstream = await agents_router._resolve_native_relay_connection(
            request,
            display["id"],
            model=display,
            expected_protocol=expected_protocol,
            label="OpenAI Chat Completions",
        )

    assert url == (
        "https://provider-1.test/v1beta"
        if helper == "gemini"
        else "https://provider-1.test/v1"
    )
    assert key == "key-1"
    assert config["api_type"] == protocol
    assert upstream == expected_model


@pytest.mark.asyncio
async def test_native_relay_rejects_disabled_connection_before_provider_call(monkeypatch):
    _disable_model_db(monkeypatch)
    model = {
        "id": "Managed GPT",
        "urlIdx": 1,
        "api_type": "responses",
        "info": {"id": "Managed GPT"},
    }
    request = _request(
        models={model["id"]: model},
        connections={
            1: {
                "enable": False,
                "api_type": "responses",
                "model_ids": ["Managed GPT;gpt-5-mini"],
            }
        },
    )

    with pytest.raises(HTTPException) as raised:
        await agents_router._responses_upstream(
            request, SimpleNamespace(model_id=model["id"]), model=model
        )

    assert raised.value.status_code == 404


@pytest.mark.asyncio
async def test_search_responses_relay_uses_authorized_responses_connection(monkeypatch):
    run = SimpleNamespace(id="run-search", model_id="conversation-model")
    model = {"id": "Deepseek v4 flash", "api_type": "responses"}
    user = _user()
    request = SimpleNamespace(headers={}, state=SimpleNamespace(metadata={}))
    observed = {}

    async def resolve_run(*_args, **kwargs):
        observed["resolve"] = kwargs
        return run, model, False

    async def responses_search_upstream(
        _request, model_id, *, model, expected_protocol, label
    ):
        observed["upstream"] = (model_id, model)
        assert expected_protocol == "openai-responses"
        assert label == "Harness Responses search"
        return (
            "https://provider.test/v1",
            "provider-key",
            {"api_type": "responses"},
            "deepseek-v4-flash",
        )

    class FakeResponse:
        status = 200
        headers = {"Content-Type": "application/json"}

        async def read(self):
            return json.dumps(
                {
                    "id": "response-search",
                    "output": [],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                }
            ).encode()

        def close(self):
            observed["closed"] = True

    class FakeSession:
        async def post(self, url, **kwargs):
            observed["post"] = (url, kwargs)
            return FakeResponse()

    async def async_value(value):
        return value

    async def record_usage(**kwargs):
        observed["billing"] = kwargs

    monkeypatch.setattr(agents_router, "_relay_run_and_model", resolve_run)
    monkeypatch.setattr(
        agents_router,
        "_resolve_native_relay_connection",
        responses_search_upstream,
    )
    monkeypatch.setattr(
        agents_router,
        "_responses_upstream",
        lambda *_args, **_kwargs: pytest.fail("conversation Responses route was used"),
    )
    monkeypatch.setattr(
        agents_router,
        "get_headers_and_cookies",
        lambda *_args, **_kwargs: async_value(({}, {})),
    )
    monkeypatch.setattr(
        agents_router,
        "_get_relay_http_session",
        lambda: async_value(FakeSession()),
    )
    monkeypatch.setattr(agents_router, "_record_relay_usage", record_usage)

    response = await agents_router._harness_openai_responses_relay(
        request,
        {
            "model": "deepseek-v4-flash",
            "input": "query",
            "store": False,
            "max_tool_calls": 5,
        },
        None,
        user,
    )

    assert response.status_code == 200
    assert observed["resolve"]["allow_search_model"] is True
    assert observed["resolve"]["search_run_id"] is None
    assert observed["upstream"] == ("Deepseek v4 flash", model)
    post_url, post_kwargs = observed["post"]
    assert post_url == "https://provider.test/v1/responses"
    assert post_kwargs["json"]["model"] == "deepseek-v4-flash"
    assert "max_tool_calls" not in post_kwargs["json"]
    assert observed["billing"]["credit_model_id"] == "Deepseek v4 flash"
    assert observed["closed"] is True


@pytest.mark.asyncio
async def test_search_responses_relay_rejects_anthropic_search_before_dispatch(
    monkeypatch,
):
    run = SimpleNamespace(id="run-search", model_id="conversation-model")
    model = {"id": "Deepseek v4 flash", "api_type": "anthropic"}
    request = SimpleNamespace(headers={}, state=SimpleNamespace(metadata={}))

    async def resolve_run(*_args, **kwargs):
        assert kwargs["allow_search_model"] is True
        return run, model, False

    monkeypatch.setattr(agents_router, "_relay_run_and_model", resolve_run)
    monkeypatch.setattr(
        agents_router,
        "_resolve_native_relay_connection",
        lambda *_args, **_kwargs: pytest.fail("mismatched search reached provider"),
    )
    monkeypatch.setattr(
        agents_router,
        "_get_relay_http_session",
        lambda: pytest.fail("mismatched search opened an HTTP session"),
    )

    with pytest.raises(HTTPException) as raised:
        await agents_router._harness_openai_responses_relay(
            request,
            {"model": "deepseek-v4-flash", "input": "query", "store": False},
            None,
            _user(),
        )

    assert raised.value.status_code == 400
    assert raised.value.detail == "Harness search model must use OpenAI Responses"
