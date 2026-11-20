import asyncio
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from open_webui.utils.library import guide, model_gateway


@pytest.mark.asyncio
async def test_timed_out_guide_keeps_the_same_provider_call_for_late_billing():
    calls = []
    respond = asyncio.Event()
    settled = asyncio.Event()

    async def provider():
        calls.append('request')
        await respond.wait()
        settled.set()

    with pytest.raises(TimeoutError):
        await model_gateway._wait_for_completion(provider(), 0.001, settle_late=True)
    assert calls == ['request']
    respond.set()
    await asyncio.wait_for(settled.wait(), 1)
    assert calls == ['request']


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


@pytest.mark.asyncio
@pytest.mark.parametrize(("protocol", "provider", "native_id", "effort", "expected"), [
    ("gemini", "google", "gemini-3-flash-preview", "medium", {"thinkingLevel": "MEDIUM", "includeThoughts": True}),
    ("anthropic", "anthropic", "claude-sonnet-5-5", "xhigh", {"effort": "xhigh"}),
    ("responses", "openai", "gpt-5.5", "off", {"effort": "none"}),
    ("responses", "openai", "gpt-5", "minimal", {"effort": "minimal", "summary": "auto"}),
])
async def test_guide_reasoning_reaches_page_and_paper_requests(monkeypatch, protocol, provider, native_id, effort, expected):
    from open_webui.routers import anthropic, gemini, openai, response

    public_id = "library-guide"
    model = {"id": public_id, "urlIdx": 0, "catalogProvider": provider,
             "catalogModelId": native_id, "api_type": protocol}
    config = SimpleNamespace(OPENAI_API_CONFIGS={"0": {"api_type": protocol}},
                             OPENAI_API_BASE_URLS=["https://gateway.test"], OPENAI_API_KEYS=["fixture-key"])
    app = SimpleNamespace(state=SimpleNamespace(MODELS={public_id: model}, OPENAI_MODELS={public_id: model},
                                                 config=config))
    request = Request({"type": "http", "app": app})
    user = SimpleNamespace(id="reader", role="admin")
    monkeypatch.setattr(openai.Models, "get_model_by_id", lambda _id: None)
    monkeypatch.setattr(openai, "check_credit_by_user_id", lambda **_kwargs: None)
    monkeypatch.setattr(openai, "get_headers_and_cookies", AsyncMock(return_value=({}, {})))
    receipt = SimpleNamespace(run=lambda **_kwargs: None, add_usage_to_resp=lambda reply: reply)
    for adapter in (anthropic, gemini, response):
        monkeypatch.setattr(adapter, "CreditDeduct", lambda **_kwargs: nullcontext(receipt))
    reply = {
        "anthropic": {"content": [{"type": "text", "text": "{}"}]},
        "gemini": {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]},
        "responses": {"status": "completed", "output": [{"type": "message", "role": "assistant",
                         "content": [{"type": "output_text", "text": "{}"}]}]},
    }[protocol]
    http = AsyncMock(return_value=SimpleNamespace(status=200, headers={}, close=lambda: None,
                                                  json=AsyncMock(return_value=reply)))
    monkeypatch.setattr(openai.aiohttp, "ClientSession", lambda **_kwargs: SimpleNamespace(post=http, close=AsyncMock()))
    monkeypatch.setattr(anthropic, "_post_with_redirect", http)

    assert effort in model_gateway.guide_reasoning_levels(model, public_id)
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose="guide",
                                               reasoning_effort=effort)
    for images in (["data:image/png;base64,aW1hZ2U="], None):
        assert (await complete(public_id, "Output JSON.", "source", images=images))["text"] == "{}"
    for call in http.call_args_list:
        if protocol == "anthropic":
            assert call.kwargs["json_data"]["output_config"] == expected
            assert call.kwargs["json_data"]["max_tokens"] == 30000
        elif protocol == "gemini":
            assert call.kwargs["json"]["generationConfig"]["thinkingConfig"] == expected
            assert call.kwargs["json"]["generationConfig"]["maxOutputTokens"] == 30000
        else:
            assert json.loads(call.kwargs["data"])["reasoning"] == expected
            assert json.loads(call.kwargs["data"])["max_output_tokens"] == 30000
    if protocol == "responses":
        reply.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        with pytest.raises(model_gateway.OutputTruncated):
            await complete(public_id, "Output JSON.", "source")


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["guide", "translate"])
async def test_library_anthropic_manual_thinking_respects_smaller_model_limit(monkeypatch, purpose):
    from open_webui.routers import anthropic, openai

    model_id = "claude-haiku-4-5"
    model = {"id": model_id, "urlIdx": 0, "catalogProvider": "anthropic", "catalogModelId": model_id,
             "api_type": "anthropic", "maxTokens": 4000, "info": {"meta": {"max_output_tokens": 1024}}}
    config = SimpleNamespace(OPENAI_API_CONFIGS={"0": {"api_type": "anthropic", "reasoning_effort": "high"}},
                             OPENAI_API_BASE_URLS=["https://gateway.test"], OPENAI_API_KEYS=["fixture-key"])
    app = SimpleNamespace(state=SimpleNamespace(MODELS={model_id: model}, OPENAI_MODELS={model_id: model}, config=config))
    monkeypatch.setattr(openai.Models, "get_model_by_id", lambda _id: None)
    monkeypatch.setattr(openai, "check_credit_by_user_id", lambda **_kwargs: None)
    receipt = SimpleNamespace(run=lambda **_kwargs: None, add_usage_to_resp=lambda reply: reply)
    monkeypatch.setattr(anthropic, "CreditDeduct", lambda **_kwargs: nullcontext(receipt))
    response = SimpleNamespace(status=200, headers={}, close=lambda: None,
                               json=AsyncMock(return_value={"content": [{"type": "text", "text": "{}"}]}))
    http = AsyncMock(return_value=response)
    monkeypatch.setattr(openai.aiohttp, "ClientSession", lambda **_kwargs: SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(anthropic, "_post_with_redirect", http)
    complete = model_gateway.openwebui_complete(Request({"type": "http", "app": app}),
        SimpleNamespace(id="reader", role="admin"), job_id="task", purpose=purpose, reasoning_effort="high")

    await complete(model_id, "Output JSON.", "source")

    payload = http.call_args.kwargs["json_data"]
    assert payload["max_tokens"] == 1024
    assert payload.get("thinking", {"type": "disabled"}) == {"type": "disabled"}


def test_guide_reasoning_levels_only_expose_known_or_declared_efforts():
    openai = {"catalogProvider": "openai"}
    assert model_gateway.guide_reasoning_levels(openai, "o3") == ("low", "medium", "high")
    assert model_gateway.guide_reasoning_levels(openai, "unknown") == ()
    custom = {**openai, "reasoningEfforts": ["medium"]}
    assert model_gateway.guide_reasoning_levels(custom, "unknown") == ("medium",)


def test_guide_cache_keys_distinguish_explicit_efforts_and_retain_default_keys():
    page = ("source", "model", "en", {}, 0, "")
    paper = ("source", "model", "en", ["recognized-page"])
    for key, args in ((guide.page_key, page), (guide.paper_key, paper)):
        assert key(*args) == key(*args, reasoning_effort=None)
        assert len({key(*args, reasoning_effort=level) for level in (None, "off", "high")}) == 3
