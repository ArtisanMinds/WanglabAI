import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from open_webui.routers import agents as agents_router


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


def _disable_model_db(monkeypatch):
    monkeypatch.setattr(agents_router.Models, "get_model_by_id", lambda _model_id: None)

    async def refresh(*_args, **_kwargs):
        return None

    monkeypatch.setattr(agents_router, "get_all_models", refresh)


def test_search_only_claims_are_rejected():
    request = SimpleNamespace(
        state=SimpleNamespace(token=SimpleNamespace(credentials="token"))
    )

    original = agents_router.decode_token
    agents_router.decode_token = lambda _token: {"harness_search": True}
    try:
        with pytest.raises(HTTPException) as raised:
            agents_router._relay_claims(request)
    finally:
        agents_router.decode_token = original

    assert raised.value.status_code == 403
    assert raised.value.detail == "Harness relay identity is required"


def test_search_relay_routes_are_registered_for_dsh_hosted_requests():
    paths = {route.path for route in agents_router.router.routes}

    assert "/relay/runs/{run_id}/messages" in paths
    assert "/relay/runs/{run_id}/chat/completions" in paths
    assert "/relay/runs/{run_id}/responses" in paths
    assert "/relay/runs/{run_id}/v1beta/models/{model_path:path}" in paths


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["native", "other-family", "other-model", "other-protocol", "no-search-tool"])
async def test_deepseek_completions_search_requires_its_signed_native_messages_route(monkeypatch, case):
    run = SimpleNamespace(id="deepseek-run", model_id="Managed DeepSeek", protocol="openai-completions")
    model = {"id": run.model_id, "catalogProvider": "deepseek" if case != "other-family" else "openai"}
    request = SimpleNamespace(headers={}, state=SimpleNamespace(metadata={}))
    claims = {
        "search_protocol": "anthropic-messages" if case != "other-protocol" else "openai-responses",
        "search_family": "deepseek",
        "search_model_id": run.model_id if case != "other-model" else "different-model",
        "search_uses_run_model": True,
    }
    monkeypatch.setattr(agents_router, "_relay_run_and_model", AsyncMock(return_value=(run, model, False)))
    monkeypatch.setattr(agents_router, "_relay_claims", lambda _request: claims)
    connection = AsyncMock(return_value=("https://provider.test/v1", "fixture-key", {}, "deepseek-v4-flash"))
    monkeypatch.setattr(agents_router, "_resolve_native_relay_connection", connection)
    monkeypatch.setattr(agents_router, "_get_relay_http_session", AsyncMock(return_value=object()))
    monkeypatch.setattr(agents_router, "_build_anthropic_headers", lambda *_args, **_kwargs: {})
    raw = b'{"id":"native-search","content":[{"type":"web_search_tool_result","content":[]}],"usage":{"input_tokens":2,"output_tokens":1}}'
    upstream = SimpleNamespace(status=200, headers={"Content-Type": "application/json"}, read=AsyncMock(return_value=raw), close=MagicMock())
    post = AsyncMock(return_value=upstream)
    monkeypatch.setattr(agents_router, "_post_with_redirect", post)
    record = AsyncMock()
    monkeypatch.setattr(agents_router, "_record_relay_usage", record)
    payload = {"model": run.model_id, "tools": [] if case == "no-search-tool" else [{"type": "web_search_20250305", "name": "web_search"}]}
    if case != "native":
        with pytest.raises(HTTPException) as error:
            await agents_router.harness_anthropic_messages_relay(request, payload, run.id, _user())
        assert error.value.status_code == 400
        connection.assert_not_awaited()
        post.assert_not_awaited()
        return
    response = await agents_router.harness_anthropic_messages_relay(request, payload, run.id, _user())
    assert response.body == raw
    assert connection.call_args.kwargs["expected_protocol"] == "openai-completions"
    assert post.call_args.args[1] == "https://provider.test/v1/messages"
    assert post.call_args.kwargs["json_data"]["model"] == "deepseek-v4-flash"
    assert post.call_args.kwargs["json_data"]["tools"] == payload["tools"]
    assert record.call_args.kwargs["raw_usage"] == {"input_tokens": 2, "output_tokens": 1}
    upstream.close.assert_called_once()


def test_relay_run_identity_rejects_path_header_mismatch():
    with pytest.raises(HTTPException) as raised:
        agents_router._relay_run_identity("path-run", "header-run")

    assert raised.value.status_code == 403


@pytest.mark.asyncio
async def test_completions_search_route_uses_the_signed_run_path(monkeypatch):
    run = SimpleNamespace(id="kimi-run", model_id="Kimi alias", protocol="openai-completions")
    request = SimpleNamespace(headers={})
    resolve_run = AsyncMock(return_value=(run, {"id": run.model_id}, False))
    relay = AsyncMock(return_value="native response")
    monkeypatch.setattr(agents_router, "_relay_run_and_model", resolve_run)
    monkeypatch.setattr(agents_router, "_dsh_native_openai_relay_enabled", lambda _model: True)
    monkeypatch.setattr(agents_router, "_native_openai_completions_relay", relay)
    payload = {"model": run.model_id, "tools": [{"type": "builtin_function", "function": {"name": "$web_search"}}]}

    result = await agents_router.harness_chat_completion_relay(
        request, payload, None, _user(), run_id=run.id
    )

    assert result == "native response"
    assert resolve_run.call_args.kwargs["run_header"] == run.id
    assert relay.call_args.args[1] == payload


@pytest.mark.asyncio
async def test_relay_run_requires_the_signed_run_header(monkeypatch):
    run = SimpleNamespace(
        id="run-header",
        status="running",
        finished_at=None,
        model_id="Managed Chat",
        protocol="openai-completions",
        chat_id="chat-header",
        message_id="message-header",
    )
    request = SimpleNamespace(state=SimpleNamespace(metadata={}))
    monkeypatch.setattr(
        agents_router,
        "_relay_claims",
        lambda _request: {"harness_relay": True, "agent_run_id": run.id},
    )
    monkeypatch.setattr(
        agents_router.Agents,
        "get_run",
        lambda run_id, user_id: (
            run if (run_id, user_id) == (run.id, "user-search") else None
        ),
    )

    with pytest.raises(HTTPException) as raised:
        await agents_router._relay_run_and_model(
            request,
            _user(),
            requested_model=run.model_id,
            run_header=None,
        )

    assert raised.value.status_code == 403
    assert raised.value.detail == "Harness relay run identity does not match"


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
        url, key, config, upstream = (
            await agents_router._resolve_native_relay_connection(
                request,
                display["id"],
                model=display,
                expected_protocol=expected_protocol,
                label="OpenAI Chat Completions",
            )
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
async def test_deepseek_chat_uses_shared_new_api_connection_labelled_messages(
    monkeypatch,
):
    _disable_model_db(monkeypatch)
    display = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "urlIdx": 1,
        "api_type": "anthropic",
        "provider_family": "deepseek",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
        "info": {"id": "Deepseek v4 flash"},
    }
    request = _request(
        models={display["id"]: display},
        provider_models={},
        connections={
            1: {
                "enable": True,
                "api_type": "anthropic",
                "model_ids": ["Deepseek v4 flash;deepseek-v4-flash"],
            }
        },
    )

    url, key, config, upstream = await agents_router._resolve_native_relay_connection(
        request,
        display["id"],
        model=display,
        expected_protocol="openai-completions",
        label="OpenAI Chat Completions",
    )

    assert url == "https://provider-1.test/v1"
    assert key == "key-1"
    assert config["api_type"] == "anthropic"
    assert upstream == "deepseek-v4-flash"


@pytest.mark.asyncio
async def test_native_relay_rejects_disabled_connection_before_provider_call(
    monkeypatch,
):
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
@pytest.mark.parametrize("terminal,compact", [(None, True), *[(kind, False) for kind in (None, "response.completed", "response.incomplete", "response.failed", "error")]])
async def test_responses_relay_forwards_conversation_search_tool_unchanged(monkeypatch, terminal, compact):
    run = SimpleNamespace(
        id="run-responses",
        model_id="conversation-model",
        protocol="openai-responses",
    )
    model = {"id": "Managed GPT", "api_type": "responses"}
    async def receive():
        await asyncio.Event().wait()

    request = SimpleNamespace(
        headers={},
        state=SimpleNamespace(metadata={}),
        receive=receive,
    )
    observed = {}
    compact_output = [{"type": "compaction", "encrypted_content": "opaque-state"}]

    async def resolve_run(*_args, **kwargs):
        observed["resolve"] = kwargs
        return run, model, False

    async def responses_upstream(_request, run, *, model):
        observed["upstream"] = (run.model_id, model)
        return (
            "https://provider.test/v1",
            "provider-key",
            {"api_type": "responses"},
            "gpt-5-mini",
        )

    class FakeResponse:
        status = 200
        headers = {"Content-Type": "text/event-stream" if terminal else "application/json"}

        @property
        def content(self):
            return self

        async def iter_any(self):
            event = json.dumps({
                "type": terminal,
                "response": {"id": "response-conversation", "usage": {"input_tokens": 1, "output_tokens": 1}},
            }).encode()
            # Forward a split terminal event before draining the HTTP trailer.
            yield b'data: {"type":"response.output_text.done","text":"answer"}\n\n'
            observed["body_forwarded"] = True
            yield b"data: " + event[:15]
            yield event[15:] + b"\n\n"
            yield b": response trailer\n\n"
            observed["eof"] = True

        async def read(self):
            return json.dumps(
                {
                    "id": "response-conversation",
                    "output": compact_output if compact else [],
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
    monkeypatch.setattr(agents_router, "_responses_upstream", responses_upstream)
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
            "model": "conversation-model",
            "input": compact_output if compact else "query",
            **({} if compact else {"store": False, "tools": [{"type": "web_search"}], "max_tool_calls": 5}),
        },
        "run-responses",
        _user(),
        compact=compact,
    )

    assert response.status_code == 200
    if terminal:
        body = b"".join([chunk async for chunk in response.body_iterator])
        assert observed["body_forwarded"] is True
        assert terminal.encode() in body
        assert b'"text":"answer"' in body
        assert b": response trailer" not in body
        assert observed["eof"] is True
        assert observed["billing"]["raw_usage"] == {"input_tokens": 1, "output_tokens": 1}
    assert observed["resolve"] == {
        "requested_model": "conversation-model",
        "run_header": "run-responses",
    }
    assert observed["upstream"] == ("conversation-model", model)
    post_url, post_kwargs = observed["post"]
    assert post_url == "https://provider.test/v1/responses" + ("/compact" if compact else "")
    assert post_kwargs["json"]["model"] == "gpt-5-mini"
    if compact:
        assert post_kwargs["json"]["input"] == compact_output
        assert "tools" not in post_kwargs["json"]
        assert json.loads(response.body)["output"] == compact_output
        assert observed["billing"]["request_purpose"] == "compaction"
        assert observed["billing"]["credit_api_path"].endswith("/responses/compact")
    else:
        assert post_kwargs["json"]["tools"] == [{"type": "web_search"}]
        assert post_kwargs["json"]["max_tool_calls"] == 5
    assert observed["billing"]["credit_model_id"] == "conversation-model"
    assert observed["closed"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["openai-completions", "anthropic-messages", "google-generative-ai"])
async def test_native_streams_retain_tail_usage_and_use_their_own_completion_marker(monkeypatch, protocol):
    run = SimpleNamespace(id="stream-run", model_id="managed-model", protocol=protocol)
    model = {"id": "managed-model"}
    request = SimpleNamespace(headers={}, state=SimpleNamespace(metadata={}))
    usage = {"input_tokens": 7, "output_tokens": 3}
    observed = {}

    def event(value):
        return b"data: " + json.dumps(value).encode() + b"\n\n"

    if protocol == "openai-completions":
        chunks = [
            event({"choices": [{"delta": {"content": "answer"}, "finish_reason": "stop"}]}),
            event({"choices": [], "usage": usage}),
            b"data: [DO", b"NE]\n\n",
        ]
    elif protocol == "anthropic-messages":
        chunks = [
            event({"type": "content_block_stop", "index": 0}),
            event({"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": usage}),
            b'data: {"type":"message_', b'stop"}\n\n',
        ]
    else:
        # Gemini has no stream-wide [DONE] marker. Candidate completion can
        # precede a separate usage chunk, so preserve the stream through EOF.
        chunks = [
            event({"candidates": [{"index": 0, "finishReason": "STOP", "content": {"parts": [{"text": "answer"}]}}]}),
            event({"usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3}}),
            event({"usage": usage}),
        ]

    class FakeResponse:
        status = 200
        headers = {"Content-Type": "text/event-stream"}

        @property
        def content(self):
            return self

        async def iter_any(self):
            for chunk in chunks:
                yield chunk
            if protocol != "google-generative-ai":
                yield b": response trailer\n\n"
            observed["eof"] = True

        def close(self):
            observed["closed"] = True

    class FakeSession:
        async def post(self, *_args, **_kwargs):
            return FakeResponse()

    async def resolve_run(*_args, **_kwargs):
        return run, model, False

    async def resolve_connection(*_args, **_kwargs):
        return "https://provider.test/v1", "fixture-key", {}, "raw-model"

    async def get_session():
        return FakeSession()

    async def headers(*_args, **_kwargs):
        return {}, {}

    async def record_usage(**kwargs):
        observed["usage"] = kwargs["raw_usage"]

    async def post_redirect(*_args, **_kwargs):
        return FakeResponse()

    monkeypatch.setattr(agents_router, "_relay_run_and_model", resolve_run)
    monkeypatch.setattr(agents_router, "_resolve_native_relay_connection", resolve_connection)
    monkeypatch.setattr(agents_router, "_get_relay_http_session", get_session)
    monkeypatch.setattr(agents_router, "get_headers_and_cookies", headers)
    monkeypatch.setattr(agents_router, "_build_anthropic_headers", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(agents_router, "_build_gemini_headers", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(agents_router, "_post_with_redirect", post_redirect)
    monkeypatch.setattr(agents_router, "_record_relay_usage", record_usage)
    payload = {"model": "managed-model", "stream": True}
    if protocol == "openai-completions":
        response = await agents_router._native_openai_completions_relay(request, payload, run, model, _user(), request_purpose=None)
    elif protocol == "anthropic-messages":
        response = await agents_router.harness_anthropic_messages_relay(request, payload, run.id, _user())
    else:
        response = await agents_router.harness_gemini_native_relay("managed-model:streamGenerateContent", request, payload, run.id, _user())
    assert b"".join([chunk async for chunk in response.body_iterator]) == b"".join(chunks)
    assert observed["closed"] is True
    for key, value in usage.items():
        assert observed["usage"][key] == value
    assert observed["eof"] is True


@pytest.mark.asyncio
async def test_gemini_relay_keeps_google_search_in_the_conversation_request(
    monkeypatch,
):
    run = SimpleNamespace(
        id="run-gemini",
        model_id="Managed Gemini",
        protocol="google-generative-ai",
    )
    model = {"id": "Managed Gemini", "api_type": "gemini"}
    request = SimpleNamespace(headers={}, state=SimpleNamespace(metadata={}))
    observed = {}

    async def resolve_run(*_args, **kwargs):
        observed["resolve"] = kwargs
        return run, model, False

    async def gemini_upstream(_request, model_id, *, model):
        observed["upstream"] = (model_id, model)
        return (
            "https://provider.test/v1beta",
            "provider-key",
            {"api_type": "gemini"},
            "gemini-2.5-pro",
        )

    class FakeResponse:
        status = 200
        headers = {"Content-Type": "application/json"}

        async def read(self):
            return json.dumps(
                {
                    "candidates": [],
                    "usageMetadata": {
                        "promptTokenCount": 1,
                        "candidatesTokenCount": 1,
                    },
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
    monkeypatch.setattr(agents_router, "_gemini_upstream", gemini_upstream)
    monkeypatch.setattr(
        agents_router, "_build_gemini_headers", lambda *_args, **_kwargs: {}
    )
    monkeypatch.setattr(
        agents_router,
        "_get_relay_http_session",
        lambda: async_value(FakeSession()),
    )
    monkeypatch.setattr(agents_router, "_record_relay_usage", record_usage)

    payload = {
        "contents": [{"role": "user", "parts": [{"text": "news"}]}],
        "tools": [{"googleSearch": {}}],
    }
    response = await agents_router.harness_gemini_native_relay(
        "Managed Gemini:generateContent",
        request,
        payload,
        "run-gemini",
        _user(),
    )

    assert response.status_code == 200
    assert observed["resolve"] == {
        "requested_model": "Managed Gemini",
        "run_header": "run-gemini",
    }
    assert observed["upstream"] == ("Managed Gemini", model)
    post_url, post_kwargs = observed["post"]
    assert post_url == (
        "https://provider.test/v1beta/models/gemini-2.5-pro:generateContent"
    )
    assert post_kwargs["json"] == payload
    assert observed["billing"]["credit_model_id"] == "Managed Gemini"
    assert observed["closed"] is True
