import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from open_webui.utils.library import guide, model_gateway


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
@pytest.mark.parametrize("purpose", ["guide", "translate", "recognize"])
async def test_library_deepseek_payload_at_gateway(monkeypatch, protocol, purpose):
    from open_webui.routers import anthropic, openai

    public_id, native_id = "Library Flash", "deepseek-flash"
    model = {"id": public_id, "urlIdx": 0, "catalogProvider": "deepseek",
             "catalogModelId": native_id,
             "info": {"meta": {"capabilities": {"vision": True}, "max_output_tokens": 12000}}}
    config = SimpleNamespace(OPENAI_API_CONFIGS={"0": {"api_type": protocol}},
                             OPENAI_API_BASE_URLS=["https://gateway.test/v1"],
                             OPENAI_API_KEYS=["fixture-key"])
    app = SimpleNamespace(state=SimpleNamespace(MODELS={public_id: model},
                                                 OPENAI_MODELS={public_id: model}, config=config))
    request = Request({"type": "http", "app": app})
    user = SimpleNamespace(id="reader", role="admin")
    monkeypatch.setattr(openai.Models, "get_model_by_id", lambda _id: None)
    monkeypatch.setattr(openai, "check_credit_by_user_id", lambda **_kwargs: None)
    monkeypatch.setattr(openai, "get_headers_and_cookies", AsyncMock(return_value=({}, {})))
    receipt = SimpleNamespace(run=lambda **_kwargs: None, add_usage_to_resp=lambda response: response)
    for adapter in (openai, anthropic):
        monkeypatch.setattr(adapter, "CreditDeduct", lambda **_kwargs: nullcontext(receipt))
    response = SimpleNamespace(status=200, headers={}, close=lambda: None,
                               json=AsyncMock(return_value={"content": [{"type": "text", "text": "{}"}],
                                    "choices": [{"message": {"content": "{}"}}]}))
    http = AsyncMock(return_value=response)
    monkeypatch.setattr(openai.aiohttp, "ClientSession",
                        lambda **_kwargs: SimpleNamespace(request=http, close=AsyncMock()))
    monkeypatch.setattr(openai, "cleanup_response", AsyncMock())
    monkeypatch.setattr(anthropic, "_post_with_redirect", http)

    effort = model_gateway.library_reasoning_effort(model, public_id)
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose=purpose,
                                               reasoning_effort=effort)
    system = guide.prompt("page", target_language="zh-CN") if purpose == "guide" else "Output JSON."
    images = ["data:image/png;base64,aW1hZ2U="] if purpose != "translate" else None
    assert (await complete(public_id, system, "source", images=images))["text"] == "{}"
    args, kwargs = http.call_args
    if protocol == "openai":
        payload = json.loads(kwargs["data"])
        assert kwargs["url"] == "https://gateway.test/v1/chat/completions"
        assert payload["reasoning_effort"] == "high"
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["messages"][0]["content"] == system
        if images:
            assert payload["messages"][-1]["content"][1]["image_url"]["url"] == images[0]
    else:
        payload = kwargs["json_data"]
        assert args[1] == "https://gateway.test/v1/messages"
        assert payload["output_config"] == {"effort": "high"}
        assert payload["system"][0]["text"] == system
        if images:
            assert payload["messages"][-1]["content"][1]["source"]["data"] == "aW1hZ2U="
    assert payload["model"] == native_id
    assert payload["thinking"] == {"type": "enabled"}
    assert payload["max_tokens"] == 12000
    assert "tools" not in payload


def test_library_model_selection_checks_provider_vision_and_explicit_effort(monkeypatch):
    from open_webui.utils import model_reasoning

    flash = {"catalogProvider": "deepseek", "catalogModelId": "deepseek-flash"}
    old_flash = {"catalogProvider": "deepseek", "catalogModelId": "deepseek-v4-flash"}
    assert model_gateway.default_library_model({"flash": old_flash}, "guide") is None
    assert model_gateway.default_library_model({"flash": old_flash}, "translate") == "flash"
    assert model_gateway.default_library_model({"old": old_flash, "alias": flash}, "guide") == "alias"
    assert model_gateway.default_library_model({"deepseek-flash": {}}, "guide") is None
    user = SimpleNamespace(settings={"wangh": {"reasoning_efforts": {"alias": "off"}}})
    assert model_gateway.library_reasoning_effort(flash, "alias", user=user) == "off"
    assert model_gateway.library_reasoning_effort(flash, "alias", "max", user=user) == "max"
    monkeypatch.setitem(model_reasoning.MODEL_REASONING_OVERRIDES, "deepseek/deepseek-flash", False)
    assert model_gateway.library_reasoning_effort(flash, "alias", user=user) is None
