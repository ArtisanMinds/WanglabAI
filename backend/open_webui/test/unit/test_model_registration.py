from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from open_webui.constants import ERROR_MESSAGES
from open_webui.models.models import ModelForm, ModelModel
from open_webui.routers import models


def request():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        OPENAI_API_CONFIGS={"0": {"models": [{
            "id": "glm-5.3-flash", "name": "GLM 5.3 Flash", "catalogProvider": "zhipu",
        }]}}, MODEL_GROUPS=[], USER_PERMISSIONS={},
    ))))


def form():
    return ModelForm(id="glm-5.3-flash", name="GLM 5.3 Flash", meta={}, params={})


@pytest.mark.asyncio
async def test_connection_directory_entry_can_be_registered_as_managed_model(monkeypatch):
    lookup = Mock(return_value=None)
    insert = Mock(return_value="saved")
    invalidate = AsyncMock()
    monkeypatch.setattr(models.Models, "get_model_by_id", lookup)
    monkeypatch.setattr(models.Models, "insert_new_model", insert)
    monkeypatch.setattr(models, "invalidate_model_directory", invalidate)
    edited = form()
    assert await models.create_new_model(
        request(), edited, SimpleNamespace(id="admin", role="admin"), db=None,
    ) == "saved"
    assert edited.meta.model_dump()["catalogModelId"] == "glm-5.3-flash"
    insert.assert_called_once_with(edited, "admin", db=None)
    invalidate.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("base_model_id", [None, "my-custom-provider-model"])
async def test_create_rejects_existing_managed_or_custom_model_without_overwriting(monkeypatch, base_model_id):
    existing = ModelModel(
        id="glm-5.3-flash", user_id="another-user", name="My custom model",
        base_model_id=base_model_id, meta={"description": "Keep my settings"},
        params={"temperature": 0.4}, access_grants=[], is_active=False,
        created_at=1, updated_at=1,
    )
    before = existing.model_dump()
    monkeypatch.setattr(models.Models, "get_model_by_id", Mock(return_value=existing))
    insert, update = Mock(), Mock()
    monkeypatch.setattr(models.Models, "insert_new_model", insert)
    monkeypatch.setattr(models.Models, "update_model_by_id", update)
    with pytest.raises(HTTPException) as error:
        await models.create_new_model(request(), form(), SimpleNamespace(id="admin", role="admin"), db=None)
    assert error.value.status_code == 409
    assert error.value.detail == ERROR_MESSAGES.MODEL_ID_TAKEN
    assert existing.model_dump() == before
    insert.assert_not_called()
    update.assert_not_called()


@pytest.mark.asyncio
async def test_connection_entry_registration_does_not_bypass_workspace_permission(monkeypatch):
    monkeypatch.setattr(models, "has_permission", Mock(return_value=False))
    lookup = Mock()
    monkeypatch.setattr(models.Models, "get_model_by_id", lookup)
    with pytest.raises(HTTPException) as error:
        await models.create_new_model(request(), form(), SimpleNamespace(id="member", role="user"), db=None)
    assert error.value.status_code == 401
    lookup.assert_not_called()


@pytest.mark.asyncio
async def test_update_still_requires_owner_or_write_access(monkeypatch):
    existing = SimpleNamespace(id="glm-5.3-flash", user_id="owner", base_model_id=None)
    monkeypatch.setattr(models.Models, "get_model_by_id", Mock(return_value=existing))
    monkeypatch.setattr(models.AccessGrants, "has_access", Mock(return_value=False))
    update = Mock()
    monkeypatch.setattr(models.Models, "update_model_by_id", update)
    with pytest.raises(HTTPException) as error:
        await models.update_model_by_id(request(), form(), SimpleNamespace(id="member", role="user"), db=None)
    assert error.value.detail == ERROR_MESSAGES.ACCESS_PROHIBITED
    update.assert_not_called()


def _directory_request():
    return SimpleNamespace(state=SimpleNamespace(), app=SimpleNamespace(state=SimpleNamespace(
        MODELS={}, BASE_MODELS=[],
        config=SimpleNamespace(
            ENABLE_BASE_MODELS_CACHE=False, OPENAI_API_BASE_URLS=["https://provider.test/v1"],
            OPENAI_API_CONFIGS={"0": {"enable": True, "models": [{"id": "gpt-4o-mini", "name": "ChatGPT 4o mini"}]}},
            MODEL_GROUPS=[], DEFAULT_MODEL_METADATA={},
        ),
    )))


def _managed(model_id, created_at=1, **fields):
    meta = {key: fields.pop(key) for key in ("catalogModelId",) if key in fields}
    return ModelModel(id=model_id, user_id="admin", name=model_id, meta=meta, params={},
                      access_grants=[], is_active=fields.pop("is_active", True),
                      created_at=created_at, updated_at=created_at, **fields)


def _directory(monkeypatch, rows):
    from open_webui.utils import models as directory

    async def fetched(*_args, **_kwargs):
        return [{"id": "gpt-4o-mini", "name": "ChatGPT 4o mini", "urlIdx": 0,
                 "api_type": "openai", "catalogModelId": "gpt-4o-mini", "owned_by": "openai"}]

    monkeypatch.setattr(directory.Models, "get_all_models", lambda: rows)
    monkeypatch.setattr(directory, "get_all_base_models", fetched)
    import asyncio
    return [(model["id"], model.get("catalogModelId")) for model in
            asyncio.run(directory.get_all_models(_directory_request()))]


@pytest.mark.parametrize("row", [
    _managed("ChatGPT 4o mini"),
    _managed("Research GPT", catalogModelId="gpt-4o-mini"),
])
def test_managed_alias_replaces_the_provider_row_it_names(monkeypatch, row):
    assert _directory(monkeypatch, [row]) == [(row.id, "gpt-4o-mini")]


def test_one_provider_row_is_claimed_once_in_creation_order(monkeypatch):
    later = _managed("Second alias", created_at=2, catalogModelId="gpt-4o-mini")
    earlier = _managed("First alias", created_at=1, catalogModelId="gpt-4o-mini")
    listed = _directory(monkeypatch, [later, earlier])
    assert sorted(listed) == [("First alias", "gpt-4o-mini"), ("Second alias", "gpt-4o-mini")]
    assert [model_id for model_id, _ in listed].count("gpt-4o-mini") == 0
    assert len({model_id for model_id, _ in listed}) == len(listed)


def test_exact_managed_row_keeps_the_provider_row_and_aliases_do_not_duplicate_it(monkeypatch):
    rows = [_managed("gpt-4o-mini"), _managed("ChatGPT 4o mini", created_at=0)]
    listed = _directory(monkeypatch, rows)
    assert ("gpt-4o-mini", "gpt-4o-mini") in listed
    assert len({model_id for model_id, _ in listed}) == len(listed)


def test_disabling_the_alias_hides_its_provider_row(monkeypatch):
    assert _directory(monkeypatch, [_managed("ChatGPT 4o mini", is_active=False)]) == []


def test_preset_on_the_native_id_still_resolves_after_its_alias_claims_the_row(monkeypatch):
    rows = [_managed("ChatGPT 4o mini"), _managed("Research", base_model_id="gpt-4o-mini")]
    assert _directory(monkeypatch, rows) == [("ChatGPT 4o mini", "gpt-4o-mini"), ("Research", "gpt-4o-mini")]
