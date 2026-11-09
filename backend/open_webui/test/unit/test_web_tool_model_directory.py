"""Tool services stay out of chat selection; model Fetch preferences survive projection."""

import asyncio
from types import SimpleNamespace

import pytest

from open_webui.models.models import ModelModel
from open_webui.routers import dsh_web
from open_webui.utils import models as model_utils
from open_webui.utils.model_capabilities import (
    is_web_tool_model, model_web_tool_defaults, with_default_web_fetch,
)


def _row(model_id, native_id=None, fetch=None):
    meta = {'catalogModelId': native_id or model_id}
    if fetch is not None:
        meta['capabilities'] = {'web_fetch': fetch}
    return ModelModel(id=model_id, name=model_id, user_id='owner', params={}, meta=meta,
                      is_active=True, created_at=1, updated_at=1)


def _request(entries, *, models=None):
    return SimpleNamespace(state=SimpleNamespace(), app=SimpleNamespace(state=SimpleNamespace(
        MODELS=models or {}, BASE_MODELS=[], config=SimpleNamespace(
            ENABLE_OPENAI_API=True, ENABLE_BASE_MODELS_CACHE=False,
            OPENAI_API_BASE_URLS=['https://gateway.test/v1'],
            OPENAI_API_CONFIGS={'0': {'enable': True, 'api_type': 'openai', 'models': entries}},
            DEFAULT_MODEL_METADATA={}, DEFAULT_MODELS=None,
        ),
    )))


def test_fetch_defaults_preserve_configured_false_without_mutating_model_metadata():
    metadata = {'capabilities': {'web_fetch': False, 'web_search': True}}
    projected = with_default_web_fetch(metadata)
    projected['capabilities']['web_search'] = False
    assert metadata['capabilities'] == {'web_fetch': False, 'web_search': True}
    assert with_default_web_fetch({})['capabilities']['web_fetch'] is True
    assert model_web_tool_defaults({}) == {'fetch': True}
    assert model_web_tool_defaults({
        'meta': {'capabilities': {'web_fetch': True, 'web_search': False}},
        'info': {'meta': metadata},
    }) == {'fetch': False, 'search': True}


@pytest.mark.parametrize('tool', ['deepseek-search', 'deepseek-fetch'])
def test_tool_identity_covers_provider_and_managed_aliases(tool):
    assert is_web_tool_model({'id': tool})
    assert is_web_tool_model({'id': 'service-alias', 'catalogModelId': tool})
    assert is_web_tool_model({'id': 'service-alias', 'info': {'base_model_id': tool}})
    assert not is_web_tool_model({'id': 'deepseek-flash'})


def test_provider_chat_directory_excludes_tools_without_changing_connection_configuration(monkeypatch):
    advertised = [{'id': name} for name in ('deepseek-flash', 'deepseek-search', 'deepseek-fetch')]

    async def fetched(*_args, **_kwargs):
        return advertised

    monkeypatch.setattr(model_utils, 'fetch_openai_models', fetched)
    request = _request(['deepseek-flash', 'deepseek-search', 'deepseek-fetch'])
    result = asyncio.run(model_utils.get_all_base_models(request))
    assert [row['id'] for row in result] == ['deepseek-flash']
    assert len(advertised) == len(request.app.state.config.OPENAI_API_CONFIGS['0']['models']) == 3


def test_composed_chat_directory_filters_service_aliases_and_preserves_fetch_false(monkeypatch):
    rows = [_row('Chat'), _row('Chat without Fetch', fetch=False),
            _row('Search service', 'deepseek-search'), _row('Fetch service', 'deepseek-fetch')]
    monkeypatch.setattr(model_utils.Models, 'get_all_models', lambda: rows)

    async def fetched(*_args, **_kwargs):
        return []

    monkeypatch.setattr(model_utils, 'get_all_base_models', fetched)
    request = _request([{'id': row.id, 'model': row.meta.model_dump()['catalogModelId']} for row in rows])
    result = asyncio.run(model_utils.get_all_models(request))
    assert [row['id'] for row in result] == ['Chat', 'Chat without Fetch']
    assert [row['info']['meta']['capabilities']['web_fetch'] for row in result] == [True, False]
    assert set(request.app.state.MODELS) == {'Chat', 'Chat without Fetch'}


def test_dsh_chat_catalog_filters_tool_aliases_even_before_composed_directory_load(monkeypatch):
    rows = [_row('Chat'), _row('Chat without Fetch', fetch=False),
            _row('Search service', 'deepseek-search'), _row('Fetch service', 'deepseek-fetch')]
    monkeypatch.setattr(model_utils.Models, 'get_all_models', lambda: rows)
    monkeypatch.setattr(model_utils.Models, 'get_models_by_ids', lambda _ids: rows)
    monkeypatch.setattr(dsh_web, 'get_filtered_models', lambda models, _user: models)
    request = _request([{'id': row.id, 'model': row.meta.model_dump()['catalogModelId']} for row in rows])
    catalog = dsh_web._authorized_model_catalog(request, SimpleNamespace(id='viewer'))
    assert set(catalog) == {'Chat', 'Chat without Fetch'}
    assert catalog['Chat']['info']['meta']['capabilities']['web_fetch'] is True
    assert catalog['Chat without Fetch']['info']['meta']['capabilities']['web_fetch'] is False
