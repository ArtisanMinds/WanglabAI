import asyncio
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from open_webui.utils.library import guide, model_gateway


@pytest.mark.asyncio
async def test_standalone_translation_validates_citations_with_protected_math():
    block = {"id": "p1", "page_index": 0, "kind": "paragraph",
             "text": "The Reynolds number Re²[12] matters (Smith, 2020).",
             "meta": {"formulas": [{"text": "Re²"}]}}
    styles = ("bracketed", "superscript", "author-year")

    async def complete(model, system, prompt):
        token = next(iter(model_gateway.protect_formulas(block)[1]))
        assert token in json.loads(prompt)["paragraph"]
        return {"text": json.dumps({"translation": f"雷诺数 {token}［12］很重要（Smith，2020）。"})}

    settings = {"model_id": "text", "target_language": "zh-CN", "glossary": {}, "citation_styles": styles}
    result = await model_gateway.translate_block(block, complete=complete, **settings)
    assert result["translation"] == "雷诺数 Re²［12］很重要（Smith，2020）。"

    async def changed(model, system, prompt):
        receipt = await complete(model, system, prompt)
        return {"text": receipt["text"].replace("12", "99")}

    with pytest.raises(ValueError, match="translation_citations_changed"):
        await model_gateway.translate_block(block, complete=changed, **settings)


@pytest.mark.asyncio
async def test_deepseek_library_completion_streams_and_collects_json(monkeypatch):
    from open_webui.routers import openai
    from starlette.responses import StreamingResponse

    model_id = "Library Flash"
    model = {"id": model_id, "catalogProvider": "deepseek", "catalogModelId": "deepseek-flash"}
    app = SimpleNamespace(state=SimpleNamespace(MODELS={model_id: model}))
    request = Request({"type": "http", "app": app})
    user = SimpleNamespace(id="reader", role="admin")
    sent = []

    async def stream():
        yield b'data: {"id":"completion-1","choices":[{"delta":{"content":"{\\\"translation\\\":"}}]}\n\n'
        frame = b'data: {"choices":[{"delta":{"content":"\\\"\xe8\xaf\x91\xe6\x96\x87\\\"}"},"finish_reason":"stop"}]}\n\n'
        for byte in frame:
            yield bytes([byte])
        yield b'data: {"choices":[],"usage":{"prompt_tokens":2,"completion_tokens":3,"total_tokens":5}}\n\n'
        yield b'data: [DONE]\n\n'

    async def generate(_request, payload, _user, **_kwargs):
        sent.append(payload)
        return StreamingResponse(stream(), media_type="text/event-stream")

    monkeypatch.setattr(openai, "generate_chat_completion", generate)
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose="translate")
    result = await complete(model_id, "Return translation JSON.", "source")

    assert sent[0]["stream"] is True
    assert json.loads(result["text"]) == {"translation": "译文"}
    assert result["usage"]["total_tokens"] == 5


@pytest.mark.asyncio
async def test_timed_out_guide_keeps_the_same_provider_call_and_uses_its_late_result():
    calls = []
    respond = asyncio.Event()

    async def provider():
        calls.append('request')
        await respond.wait()
        return 'settled response'

    completion = asyncio.create_task(model_gateway._wait_for_completion(provider(), 0, settle_late=True))
    await asyncio.sleep(0.01)
    assert calls == ['request']
    assert not completion.done()
    respond.set()
    assert await asyncio.wait_for(completion, 1) == 'settled response'
    assert calls == ['request']


@pytest.fixture
def mock_library_gateway(monkeypatch):
    from open_webui.routers import anthropic, openai, response as responses

    monkeypatch.setattr(openai.Models, "get_model_by_id", lambda _id: None)
    monkeypatch.setattr(openai, "check_credit_by_user_id", lambda **_kwargs: None)
    monkeypatch.setattr(openai, "get_headers_and_cookies", AsyncMock(return_value=({}, {})))
    receipt = SimpleNamespace(run=lambda **_kwargs: None, add_usage_to_resp=lambda response: response)
    for adapter in (openai, anthropic, responses):
        monkeypatch.setattr(adapter, "CreditDeduct", lambda **_kwargs: nullcontext(receipt))
    response = SimpleNamespace(status=200, headers={}, close=lambda: None,
                               json=AsyncMock(return_value={"content": [{"type": "text", "text": "{}"}],
                                    "choices": [{"message": {"content": "{}"}}]}))
    http = AsyncMock(return_value=response)
    monkeypatch.setattr(openai.aiohttp, "ClientSession",
                        lambda **_kwargs: SimpleNamespace(request=http, post=http, close=AsyncMock()))
    monkeypatch.setattr(openai, "cleanup_response", AsyncMock())
    monkeypatch.setattr(anthropic, "_post_with_redirect", http)

    def gateway(model, protocol):
        catalog = {model["id"]: model}
        config = SimpleNamespace(OPENAI_API_CONFIGS={"0": {"api_type": protocol}},
                                 OPENAI_API_BASE_URLS=["https://gateway.test/v1"],
                                 OPENAI_API_KEYS=["fixture-key"])
        app = SimpleNamespace(state=SimpleNamespace(MODELS=catalog, OPENAI_MODELS=catalog, config=config))
        return Request({"type": "http", "app": app}), SimpleNamespace(id="reader", role="admin"), http

    return gateway


@pytest.mark.asyncio
@pytest.mark.parametrize("status,code,expected", [(402, "", 402), (429, "insufficient_quota", 402),
                                                (429, "subscription_concurrency_limit", 429)])
async def test_guide_preserves_upstream_quota_and_concurrency_status(mock_library_gateway, status, code, expected):
    from fastapi import HTTPException

    model = {"id": "deepseek-flash", "urlIdx": 0, "catalogProvider": "deepseek"}
    request, user, http = mock_library_gateway(model, "openai")
    http.return_value.status = status
    http.return_value.json.return_value = {"error": {"code": code, "message": "provider fixture"}}
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose="guide")
    with pytest.raises(HTTPException) as caught:
        await complete(model["id"], "Output JSON.", "source")
    assert (caught.value.status_code, caught.value.detail) == (expected, "library_provider_http_error")
    assert http.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    {"code": "content_filter", "message": "provider fixture"},
    {"message": "status_code=400, rejected for security reasons 经审查,你的输入/模型输出不合法"},
])
async def test_guide_reports_provider_content_filter(mock_library_gateway, error):
    model = {"id": "deepseek-flash", "urlIdx": 0, "catalogProvider": "deepseek"}
    request, user, http = mock_library_gateway(model, "openai")
    http.return_value.status = 400
    http.return_value.json.return_value = {"error": error}
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose="guide")
    with pytest.raises(ValueError, match="^model_content_filtered$"):
        await complete(model["id"], "Output JSON.", "source")
    assert http.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
@pytest.mark.parametrize("purpose", ["guide", "translate", "recognize"])
async def test_library_deepseek_payload_at_gateway(mock_library_gateway, protocol, purpose):
    public_id, native_id = "Library Flash", "deepseek-flash"
    model = {"id": public_id, "urlIdx": 0, "catalogProvider": "deepseek",
             "catalogModelId": native_id,
             "info": {"meta": {"capabilities": {"vision": True}, "max_output_tokens": 12000}}}
    request, user, http = mock_library_gateway(model, protocol)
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
        assert payload["reasoning_effort"] == "low"
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["messages"][0]["content"] == system
        if images:
            assert payload["messages"][-1]["content"][1]["image_url"]["url"] == images[0]
    else:
        payload = kwargs["json_data"]
        assert args[1] == "https://gateway.test/v1/messages"
        assert payload["output_config"] == {"effort": "low"}
        assert payload["system"][0]["text"] == system
        if images:
            assert payload["messages"][-1]["content"][1]["source"]["data"] == "aW1hZ2U="
    assert payload["model"] == native_id
    assert payload["thinking"] == {"type": "enabled"}
    assert payload["max_tokens"] == 12000
    assert "tools" not in payload
    assert payload["stream"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose,images,requested,expected", [
    ("guide", ["data:image/png;base64,aW1hZ2U="], "high", "low"),
    ("guide", ["data:image/png;base64,aW1hZ2U="] * 2, "high", "high"),
    ("guide", None, "high", "high"),
    ("translate", None, "high", "low"),
    ("recognize", ["data:image/png;base64,aW1hZ2U="], "max", "low"),
    ("guide", ["data:image/png;base64,aW1hZ2U="], "off", None),
    ("tex", None, "high", "high"),
])
async def test_library_stage_reasoning_preserves_summary_and_off(
    mock_library_gateway, purpose, images, requested, expected,
):
    model = {"id": "deepseek-flash", "urlIdx": 0, "catalogProvider": "deepseek"}
    request, user, http = mock_library_gateway(model, "openai")
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose=purpose,
                                                reasoning_effort=requested)
    await complete(model["id"], "Output JSON.", "source", images=images)
    payload = json.loads(http.call_args.kwargs["data"])
    assert payload.get("reasoning_effort") == expected
    assert payload["thinking"]["type"] == ("disabled" if requested == "off" else "enabled")


@pytest.mark.asyncio
async def test_formula_page_preserves_reasoning_without_detail_images(mock_library_gateway):
    model = {"id": "deepseek-flash", "urlIdx": 0, "catalogProvider": "deepseek"}
    request, user, http = mock_library_gateway(model, "openai")
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose="guide",
                                                reasoning_effort="high", preserve_reasoning=True)
    await complete(model["id"], "Output JSON.", "source", images=["data:image/png;base64,aW1hZ2U="])
    assert json.loads(http.call_args.kwargs["data"])["reasoning_effort"] == "high"


@pytest.mark.asyncio
@pytest.mark.parametrize("model_id,capacity,task_limit,expected", [
    ("deepseek-flash", 64000, None, 64000), ("deepseek-flash", 12000, None, 12000),
    ("deepseek-flash", 64000, 2048, 2048), ("deepseek-flash", None, None, 393216),
    ("unknown-text", None, None, 30000),
])
async def test_guide_uses_declared_output_capacity_and_explicit_task_budget(
    mock_library_gateway, model_id, capacity, task_limit, expected,
):
    model = {"id": model_id, "urlIdx": 0, "catalogProvider": "deepseek",
             "info": {"meta": {"max_output_tokens": capacity}}}
    request, user, http = mock_library_gateway(model, "openai")
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose="guide",
                                                reasoning_effort="high", max_output_tokens=task_limit)
    await complete(model["id"], "Output JSON.", "source")
    assert json.loads(http.call_args.kwargs["data"])["max_tokens"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("effort", ["low", "medium", "high", "xhigh", "max"])
@pytest.mark.parametrize("purpose", ["guide", "tex"])
async def test_gpt_63_astra_library_reasoning_reaches_responses(mock_library_gateway, effort, purpose):
    public_id, native_id = "Library Astra", "gpt-6.3-astra"
    model = {"id": public_id, "urlIdx": 0, "api_type": "responses", "catalogProvider": "openai",
             "catalogModelId": native_id}
    request, user, http = mock_library_gateway(model, "responses")
    assert model_gateway.text_reasoning_levels(model, public_id) == ("low", "medium", "high", "xhigh", "max")
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose=purpose,
                                                reasoning_effort=effort)
    await complete(public_id, "Output JSON.", "Synthetic source.")
    http.assert_awaited_once()
    assert http.call_args.args[0] == "https://gateway.test/v1/responses"
    payload = json.loads(http.call_args.kwargs["data"])
    assert payload["model"] == native_id
    assert payload["reasoning"]["effort"] == effort


@pytest.mark.asyncio
@pytest.mark.parametrize(("provider", "native_id", "effort", "thinking"), [
    ("moonshotai", "kimi-k3", "max", None),
    ("moonshotai", "kimi-k3.1-pro", "low", None),
    ("deepseek", "deepseek-flash", "max", {"type": "enabled"}),
    ("deepseek", "deepseek-flash", "off", {"type": "disabled"}),
    ("doubao", "doubao-seed-2-1-lite-260915", "minimal", {"type": "enabled"}),
    ("doubao", "doubao-seed-2-1-lite-260915", "xhigh", {"type": "enabled"}),
    ("doubao", "doubao-seed-2-1-lite-260915", "max", {"type": "enabled"}),
    ("doubao", "doubao-seed-2-1-lite-260915", "off", {"type": "disabled"}),
])
async def test_writing_reasoning_reaches_chat_completions(mock_library_gateway, monkeypatch, provider, native_id,
                                                         effort, thinking):
    from open_webui.utils import model_reasoning

    if provider == "moonshotai":
        monkeypatch.setitem(model_reasoning.MODEL_REASONING_OVERRIDES, f"{provider}/{native_id}",
                            {"low": "low", "high": "high", "max": "max"})
    public_id = "Library writing model"
    model = {"id": public_id, "urlIdx": 0, "api_type": "openai", "catalogProvider": provider,
             "catalogModelId": native_id}
    request, user, http = mock_library_gateway(model, "openai")
    assert effort in model_gateway.text_reasoning_levels(model, public_id)
    complete = model_gateway.openwebui_complete(request, user, job_id="task", purpose="tex", reasoning_effort=effort)

    assert (await complete(public_id, "Output JSON.", "Synthetic LaTeX source."))["text"] == "{}"

    http.assert_awaited_once()
    assert http.call_args.kwargs["url"] == "https://gateway.test/v1/chat/completions"
    payload = json.loads(http.call_args.kwargs["data"])
    assert payload["model"] == native_id
    assert payload["response_format"] == {"type": "json_object"}
    if effort == "off":
        assert "reasoning_effort" not in payload
    else:
        assert payload["reasoning_effort"] == effort
    assert payload.get("thinking") == thinking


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
    for index, call in enumerate(http.call_args_list):
        actual_expected = dict(expected)
        if index == 0 and effort not in {"off", "minimal"}:
            actual_expected["thinkingLevel" if protocol == "gemini" else "effort"] = "LOW" if protocol == "gemini" else "low"
        if protocol == "anthropic":
            assert call.kwargs["json_data"]["output_config"] == actual_expected
            assert call.kwargs["json_data"]["max_tokens"] == 30000
        elif protocol == "gemini":
            assert call.kwargs["json"]["generationConfig"]["thinkingConfig"] == actual_expected
            assert call.kwargs["json"]["generationConfig"]["maxOutputTokens"] == 30000
        else:
            assert json.loads(call.kwargs["data"])["reasoning"] == actual_expected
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
