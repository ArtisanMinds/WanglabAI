import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route

from open_webui.routers import agents
from open_webui.utils import files, middleware


@pytest.fixture
def image_tool(monkeypatch):
    app = Starlette(routes=[Route(
        "/api/v1/files/{id}/content", lambda request: None,
        name="get_file_content_by_id",
    )])
    request = Request({
        "type": "http", "method": "POST", "scheme": "http",
        "server": ("testserver", 80), "path": "/tools/execute",
        "query_string": b"", "headers": [], "app": app,
    })
    run = SimpleNamespace(
        id="run-a", model_id="conversation-model", protocol="anthropic-messages",
        chat_id="chat-a", message_id="message-a",
    )
    user = SimpleNamespace(id="user-a", role="user")
    capabilities = {"is_image_model": True, "image_resolutions": ["1K", "2K"]}
    model = {"id": "gpt-image-2.5-flare", "is_image_model": True, "info": {"meta": {"capabilities": capabilities}}}
    resolver = AsyncMock(return_value=(model["id"], model))
    access = Mock()
    credit = Mock()
    owner = Mock(return_value=SimpleNamespace(meta={"content_type": "image/png"}))
    receipt = AsyncMock()
    save = AsyncMock()
    monkeypatch.setattr(agents, "BYPASS_MODEL_ACCESS_CONTROL", False)
    monkeypatch.setattr(agents, "_resolve_authorized_relay_model", resolver)
    from open_webui.routers import dsh_web
    catalog = {model["id"]: {**model, "catalogModelId": model["id"]}}
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda _request, _user: catalog)
    monkeypatch.setattr(agents, "check_model_access", access)
    monkeypatch.setattr(agents.Models, "get_model_by_id", Mock(return_value=None))
    monkeypatch.setattr(agents, "ensure_sufficient_credit", credit)
    monkeypatch.setattr(agents.Files, "get_file_by_id_and_user_id", owner)
    monkeypatch.setattr(agents, "load_agent_run_payload", Mock(return_value={
        "metadata": {"session_id": "browser-a", "chat_id": "spoofed", "image_generation": {"resolution": "4K"}},
    }))
    monkeypatch.setattr(agents, "_record_relay_usage", receipt)
    monkeypatch.setattr(files, "get_conversation_workspace_target", Mock(return_value=None))
    monkeypatch.setattr(files, "save_generated_images_to_workspace", save)
    monkeypatch.setattr(files, "upload_file_handler", Mock(return_value=SimpleNamespace(id="generated-a", filename="result.png")))
    monkeypatch.setattr(files.Chats, "insert_chat_files", Mock())
    return SimpleNamespace(
        request=request, run=run, user=user, model=model, catalog=catalog,
        resolver=resolver, access=access, credit=credit, owner=owner,
        receipt=receipt, save=save,
    )


@pytest.mark.asyncio
async def test_image_tool_uses_flare_and_existing_storage_billing_without_switching_conversation(image_tool, monkeypatch):
    tool = image_tool
    loader = Mock(return_value="data:image/png;base64,aW1hZ2U=")
    monkeypatch.setattr(middleware, "get_image_base64_from_url", loader)

    async def generate(request, payload, user):
        assert payload["model"] == "gpt-image-2.5-flare"
        assert payload["image_generation"] == {"resolution": "1K", "aspectRatio": "auto"}
        assert payload["messages"] == [{"role": "user", "content": [
            {"type": "text", "text": "a fox"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,aW1hZ2U="}},
        ]}]
        assert payload["metadata"]["chat_id"] == "chat-a"
        assert request.state.credit_idempotency_prefix == "provider"
        request.state.new_api_request_id = "receipt-a"
        request.state.provider_base_url = "https://new-api.test/v1"
        return {
            "id": "provider-a", "model": "gpt-image-2.5-flare",
            "choices": [{"message": {"content": "data:image/png;base64,aW1hZ2U="}}],
            "usage": {"prompt_tokens": 10},
        }

    monkeypatch.setattr(agents, "generate_image_completion", generate)
    result = await agents.execute_image_generation_tool(
        tool.request, tool.run, tool.user,
        {"prompt": "a fox", "reference_image_ids": ["reference-a"]}, call_id="call-a",
    )
    assert tool.run.model_id == "conversation-model"
    assert result["model"] == "gpt-image-2.5-flare"
    assert result["images"] == [{"id": "generated-a", "url": "/api/v1/files/generated-a/content"}]
    assert "![Generated Image](/api/v1/files/generated-a/content)" in result["content"]
    assert "[Download](/api/v1/files/generated-a/content?attachment=true)" in result["content"]
    assert "data:image/" not in result["content"]
    loader.assert_called_once_with("/api/v1/files/reference-a/content", tool.user)
    tool.owner.assert_called_once_with("reference-a", "user-a")
    tool.resolver.assert_awaited_once_with(tool.request, tool.user, "gpt-image-2.5-flare")
    tool.access.assert_called_once_with(tool.user, tool.model, model_info=None)
    tool.credit.assert_called_once()
    tool.save.assert_awaited_once_with(tool.request, tool.user)
    receipt = tool.receipt.call_args.kwargs
    assert receipt["run"] is tool.run
    assert receipt["credit_model_id"] == "gpt-image-2.5-flare"
    assert receipt["credit_api_path"] == "/api/v1/agents/relay/images"
    assert receipt["provider_request_id"] == "receipt-a"
    assert receipt["request_hash"] == "run-a:image-tool:call-a"


def _capture(seen):
    async def generate(request, payload, user):
        seen.update(model=payload["model"], options=payload["image_generation"])
        return await _generated(request, payload, user)
    return generate


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [
    {"wangh": {"image_tool": {"model": "gpt-image-2.5-sunburst", "resolution": "1K"}}},
    # Saved before the setting moved to the account's model settings.
    {"ui": {"imageToolModel": "gpt-image-2.5-sunburst"}},
])
async def test_image_tool_uses_account_selected_authorized_model(image_tool, monkeypatch, settings):
    tool = image_tool
    tool.user.settings = settings
    sunburst = {**tool.model, "id": "gpt-image-2.5-sunburst"}
    tool.catalog["gpt-image-2.5-sunburst"] = sunburst
    tool.resolver.return_value = ("gpt-image-2.5-sunburst", sunburst)
    seen = {}
    monkeypatch.setattr(agents, "generate_image_completion", _capture(seen))
    result = await agents.execute_image_generation_tool(tool.request, tool.run, tool.user, {"prompt": "test"}, call_id="c")
    tool.resolver.assert_awaited_once_with(tool.request, tool.user, "gpt-image-2.5-sunburst")
    assert seen["model"] == "gpt-image-2.5-sunburst"
    assert result["model"] == "gpt-image-2.5-sunburst"
    assert "fallback_from" not in result


@pytest.mark.asyncio
@pytest.mark.parametrize("saved", ["gpt-image-2.5-sunburst", "gpt-6.1-sol"])
async def test_image_tool_falls_back_when_the_saved_model_is_unusable(image_tool, monkeypatch, saved):
    tool = image_tool
    # Revoked, or no longer an image model.
    tool.catalog["gpt-6.1-sol"] = {"id": "gpt-6.1-sol", "catalogModelId": "gpt-6.1-sol"}
    tool.user.settings = {"wangh": {"image_tool": {"model": saved, "resolution": "2K"}}}
    seen = {}
    monkeypatch.setattr(agents, "generate_image_completion", _capture(seen))
    result = await agents.execute_image_generation_tool(tool.request, tool.run, tool.user, {"prompt": "x"}, call_id="c")
    tool.resolver.assert_awaited_once_with(tool.request, tool.user, "gpt-image-2.5-flare")
    assert seen == {"model": "gpt-image-2.5-flare", "options": {"resolution": "2K", "aspectRatio": "auto"}}
    assert result["model"] == "gpt-image-2.5-flare"
    assert result["fallback_from"] == saved
    assert tool.receipt.call_args.kwargs["credit_model_id"] == "gpt-image-2.5-flare"


@pytest.mark.asyncio
async def test_image_tool_fails_only_without_any_image_model(image_tool, monkeypatch):
    tool = image_tool
    tool.catalog.clear()
    tool.catalog["gpt-6.1-sol"] = {"id": "gpt-6.1-sol"}
    tool.user.settings = {"wangh": {"image_tool": {"model": "gpt-image-2.5-sunburst", "resolution": "1K"}}}
    generate = AsyncMock()
    monkeypatch.setattr(agents, "generate_image_completion", generate)
    with pytest.raises(HTTPException) as error:
        await agents.execute_image_generation_tool(tool.request, tool.run, tool.user, {"prompt": "x"}, call_id="c")
    assert error.value.status_code == 404
    tool.resolver.assert_not_awaited()
    tool.credit.assert_not_called()
    generate.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    {"prompt": "x", "model": "other-model"},
    {"prompt": "x", "reference_image_ids": ["https://evil.test/image.png"]},
    {"prompt": "x", "reference_image_ids": ["../secret"]},
    {"prompt": "x", "reference_image_ids": None},
    {"prompt": "x", "reference_image_ids": ["a", "a"]},
    {"prompt": "![reference](https://evil.test/image.png)"},
    {"prompt": " "},
])
async def test_image_tool_rejects_invalid_inputs_before_model_resolution(image_tool, arguments):
    with pytest.raises(HTTPException) as error:
        await agents.execute_image_generation_tool(
            image_tool.request, image_tool.run, image_tool.user, arguments, call_id="c",
        )
    assert error.value.status_code == 400
    image_tool.resolver.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["catalog", "access", "credit", "owner"])
async def test_image_tool_rejects_denied_requests_before_generation(image_tool, monkeypatch, failure):
    tool = image_tool
    if failure == "catalog":
        tool.resolver.side_effect = HTTPException(404, "Model unavailable")
    elif failure == "access":
        tool.access.side_effect = HTTPException(403, "Denied")
    elif failure == "credit":
        tool.credit.side_effect = HTTPException(402, "Insufficient credit")
    else:
        tool.owner.return_value = None
    generate = AsyncMock()
    monkeypatch.setattr(agents, "generate_image_completion", generate)
    with pytest.raises(HTTPException):
        await agents.execute_image_generation_tool(
            tool.request, tool.run, tool.user,
            {"prompt": "x", "reference_image_ids": ["reference-a"]}, call_id="c",
        )
    generate.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["error", "cancel"])
async def test_image_tool_preserves_issued_provider_receipt_on_failure(image_tool, monkeypatch, failure):
    tool = image_tool

    async def generate(request, *_args):
        request.state.new_api_request_id = "issued-a"
        request.state.provider_base_url = "https://new-api.test/v1"
        if failure == "cancel":
            raise asyncio.CancelledError()
        raise HTTPException(502, "Image generation failed")

    monkeypatch.setattr(agents, "generate_image_completion", generate)
    exception = asyncio.CancelledError if failure == "cancel" else HTTPException
    with pytest.raises(exception):
        await agents.execute_image_generation_tool(
            tool.request, tool.run, tool.user, {"prompt": "x"}, call_id="c",
        )
    tool.receipt.assert_awaited_once()
    assert tool.receipt.call_args.kwargs["provider_request_id"] == "issued-a"
    assert tool.receipt.call_args.kwargs["credit_model_id"] == "gpt-image-2.5-flare"
    tool.save.assert_not_awaited()


async def _generated(request, payload, user):
    request.state.new_api_request_id = "receipt-a"
    return {"id": "provider-a", "choices": [{"message": {"content": "data:image/png;base64,aW1hZ2U="}}]}


@pytest.mark.asyncio
@pytest.mark.parametrize("saved,expected", [(None, "1K"), ("2K", "2K"), ("4K", "2K")])
async def test_image_tool_applies_aspect_presets_at_the_saved_resolution(image_tool, monkeypatch, saved, expected):
    tool = image_tool
    if saved is not None:
        tool.user.settings = {"wangh": {"image_tool": {"resolution": saved}}}
    seen = {}
    monkeypatch.setattr(agents, "generate_image_completion", _capture(seen))
    result = await agents.execute_image_generation_tool(
        tool.request, tool.run, tool.user, {"prompt": "x", "aspect_ratio": "16:9"}, call_id="c",
    )
    # The fixture model offers 1K and 2K, so a saved 4K is clamped.
    assert seen == {"model": "gpt-image-2.5-flare", "options": {"resolution": expected, "aspectRatio": "16:9"}}
    assert {key: result[key] for key in ("model", "resolution", "aspect_ratio")} == {
        "model": "gpt-image-2.5-flare", "resolution": expected, "aspect_ratio": "16:9",
    }
    assert "fallback_from" not in result


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    {"prompt": "x", "aspect_ratio": "5:4"},
    {"prompt": "x", "resolution": "4K"},
])
async def test_image_tool_rejects_unknown_presets(image_tool, arguments):
    with pytest.raises(HTTPException) as error:
        await agents.execute_image_generation_tool(
            image_tool.request, image_tool.run, image_tool.user, arguments, call_id="c",
        )
    assert error.value.status_code == 400
    image_tool.resolver.assert_not_awaited()


def test_generated_image_data_reads_only_owned_images(tmp_path, monkeypatch):
    from open_webui.storage import provider

    image = tmp_path / "image.png"
    image.write_bytes(b"png")
    records = {
        "image-a": SimpleNamespace(path=str(image), meta={"content_type": "image/png"}),
        "text-a": SimpleNamespace(path=str(image), meta={"content_type": "text/plain"}),
        "missing-a": SimpleNamespace(path=str(tmp_path / "missing.png"), meta={"content_type": "image/png"}),
    }
    owner = Mock(side_effect=lambda file_id, user_id: records.get(file_id) if user_id == "user-a" else None)
    monkeypatch.setattr(agents.Files, "get_file_by_id_and_user_id", owner)
    monkeypatch.setattr(provider.Storage, "get_file", lambda path: path)
    images = [{"id": key} for key in ("image-a", "text-a", "missing-a", "foreign-a")] + [{"id": 1}, "image-a"]
    assert agents.generated_image_data(images, SimpleNamespace(id="user-a")) == [
        {"id": "image-a", "media_type": "image/png", "data": "cG5n"},
    ]


@pytest.mark.asyncio
async def test_image_tool_uses_the_managed_alias_of_its_native_model(image_tool, monkeypatch):
    tool = image_tool
    tool.catalog.clear()
    tool.catalog.update({
        "Text model": {"id": "Text model", "catalogModelId": "gpt-6.1-sol"},
        "Studio Flare": {"id": "Studio Flare", "catalogModelId": "gpt-image-2.5-flare", "is_image_model": True},
    })
    alias = tool.catalog["Studio Flare"]
    tool.resolver.return_value = ("Studio Flare", alias)
    seen = {}

    async def generate(request, payload, user):
        seen["model"] = payload["model"]
        return await _generated(request, payload, user)

    monkeypatch.setattr(agents, "generate_image_completion", generate)
    result = await agents.execute_image_generation_tool(
        tool.request, tool.run, tool.user, {"prompt": "x"}, call_id="c",
    )
    assert [call.args[2] for call in tool.resolver.await_args_list] == ["Studio Flare"]
    assert seen == {"model": "Studio Flare"}
    assert result["model"] == "Studio Flare"
    assert tool.receipt.call_args.kwargs["credit_model_id"] == "Studio Flare"


def test_image_tool_prefers_081_flare_over_newer_catalog_entries():
    models = {
        "gpt-image-2.6-flare": {"id": "gpt-image-2.6-flare"},
        "gpt-image-2.5-flare": {"id": "gpt-image-2.5-flare"},
    }
    assert agents._image_tool_choice(models, None) == ("gpt-image-2.5-flare", None)
    assert agents._image_tool_choice(models, "removed-model") == ("gpt-image-2.5-flare", "removed-model")
    assert agents._image_tool_choice(models, "gpt-image-2.6-flare") == ("gpt-image-2.6-flare", None)
