import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from open_webui.models.models import ModelModel
from open_webui.routers import openai, tasks
from open_webui.utils.task import parse_generated_title


TITLE_MODEL = "doubao-seed-2.1-lite"


def _request(models):
    state = SimpleNamespace(
        MODELS=models,
        OPENAI_MODELS=dict(models),
        config=SimpleNamespace(
            TASK_MODEL="",
            ENABLE_TITLE_GENERATION=True,
            TITLE_GENERATION_PROMPT_TEMPLATE="",
        ),
    )
    return Request({"type": "http", "app": SimpleNamespace(state=state), "headers": []})


def test_task_config_reads_application_configuration():
    request = _request({})
    values = {
        "TASK_MODEL": "title-model",
        "ENABLE_TITLE_GENERATION": False,
        "TITLE_GENERATION_PROMPT_TEMPLATE": "Title: {{MESSAGES}}",
    }
    request.app.state.config = SimpleNamespace(**values)

    assert asyncio.run(tasks.get_task_config(request)) == {
        "TITLE_GENERATION_MODEL": TITLE_MODEL,
        "ENABLE_TITLE_GENERATION": False,
        "TITLE_GENERATION_PROMPT_TEMPLATE": "Title: {{MESSAGES}}",
    }


def test_task_config_update_ignores_legacy_and_current_model_fields():
    app = FastAPI()
    app.include_router(tasks.router)
    app.state.config = _request({}).app.state.config
    app.state.config.TASK_MODEL = "legacy-title-model"
    app.dependency_overrides[tasks.get_verified_user] = lambda: SimpleNamespace(role="user")
    form = {
        "TASK_MODEL": "gpt-title",
        "TITLE_GENERATION_MODEL": "untrusted-override",
        "ENABLE_TITLE_GENERATION": False,
        "TITLE_GENERATION_PROMPT_TEMPLATE": "Title: {{MESSAGES}}",
    }
    with TestClient(app) as client:
        response = client.post("/config/update", json=form)
        assert response.status_code == 401
        assert app.state.config.TASK_MODEL == "legacy-title-model"

        app.dependency_overrides[tasks.get_admin_user] = lambda: SimpleNamespace(role="admin")
        response = client.post("/config/update", json=form)

    assert response.status_code == 200
    assert response.json() == {
        "TITLE_GENERATION_MODEL": TITLE_MODEL,
        "ENABLE_TITLE_GENERATION": False,
        "TITLE_GENERATION_PROMPT_TEMPLATE": "Title: {{MESSAGES}}",
    }
    assert app.state.config.TASK_MODEL == "legacy-title-model"


def test_generated_title_extracts_openwebui_json_without_prompt_fallback():
    assert (
        parse_generated_title(
            'Here is the requested title:\n```json\n{"title":"Inspect candidate runtime"}\n```'
        )
        == "Inspect candidate runtime"
    )
    assert parse_generated_title("Inspect candidate runtime") is None
    assert parse_generated_title('{"title":"25"}') is None


def test_responses_output_text_is_used_for_title_generation():
    assert tasks._title_from_response({
        "output_text": '{"title":"Workspace routing"}',
    }) == "Workspace routing"
    assert tasks._title_from_response({
        "output_text": [
            {"type": "output_text", "text": '{"title":"Model selection"}'}
        ],
    }) == "Model selection"


@pytest.mark.parametrize("content", [
    '<think>Return {"title":"example"} for this request.</think>\n{"title":"画猫图片创作"}',
    'Example: {"title":"example"}\nFinal answer:\n```json\n{"title":"画猫图片创作"}\n```',
    'Some {unstructured} text before {"title":"画猫图片创作"}',
])
def test_generated_title_reads_final_json_without_reasoning_or_example(content):
    assert parse_generated_title(content) == "画猫图片创作"


@pytest.mark.parametrize("content", [
    '{"title":"New Chat"}', '{"title":"新对话"}',
    '<think>{"title":"Unfinished reasoning"}',
    '<think>{"title":"Only reasoning"}</think>',
    '{"title":"Example"}\n{"title":"25"}',
])
def test_title_placeholder_or_reasoning_is_not_a_generated_answer(content):
    assert parse_generated_title(content) is None


def test_title_response_accepts_structured_content_blocks_without_text_fallback():
    response = {
        "output": [{
            "type": "message",
            "content": [{"type": "output_text", "text": '{"title":"Terminal setup"}'}],
        }],
    }
    assert tasks._title_from_response(response) == "Terminal setup"
    assert tasks._title_from_response({"output_text": "Terminal setup"}) is None
    assert tasks._title_from_response({"output_text": '{"title":"2026-09-02"}'}) is None


def test_title_response_reassembles_json_split_across_text_blocks():
    response = {
        "choices": [{"message": {"content": [
            {"type": "text", "text": '{"title":'},
            {"type": "text", "text": '"Image editing"}'},
        ]}}],
    }
    assert tasks._title_from_response(response) == "Image editing"
    assert tasks._title_from_response({
        "choices": [{"message": {"content": [
            {"type": "image", "image_url": '{"title":"Not a text response"}'},
        ]}}],
    }) is None


def test_numeric_generated_title_is_not_persisted_or_emitted():
    update_title = AsyncMock()
    emit = AsyncMock()

    with (
        patch.object(
            tasks,
            "generate_title",
            AsyncMock(
                return_value={
                    "choices": [{"message": {"content": '{"title":"25"}'}}]
                }
            ),
        ),
        patch.object(tasks.Chats, "update_chat_title_if_current_in", update_title),
    ):
        title = asyncio.run(
            tasks.generate_and_persist_title(
                _request({}),
                SimpleNamespace(id="user-title"),
                chat_id="chat-title",
                model_id="model-title",
                messages=[{"role": "user", "content": "Fix workspace loading"}],
                event_emitter=emit,
            )
        )

    assert title is None
    update_title.assert_not_called()
    emit.assert_not_awaited()


def test_invalid_title_retries_once_and_only_persists_the_structured_result():
    generate = AsyncMock(side_effect=[
        {"choices": [{"message": {"content": "An unstructured reply"}}]},
        {"choices": [{"message": {"content": '{"title":"Image editing"}'}}]},
    ])
    update = MagicMock(return_value=SimpleNamespace(title="Image editing"))
    emit = AsyncMock()
    with (
        patch.object(tasks, "generate_title", generate),
        patch.object(tasks.Chats, "update_chat_title_if_current_in", update),
    ):
        title = asyncio.run(tasks.generate_and_persist_title(
            _request({}), SimpleNamespace(id="owner"), chat_id="chat-title",
            model_id="image", messages=[{"role": "user", "content": "Edit this image"}],
            event_emitter=emit,
        ))
    assert title == "Image editing"
    assert generate.await_count == 2
    assert "title_retry" not in generate.await_args_list[0].args[1]
    assert generate.await_args_list[1].args[1]["title_retry"] is True
    update.assert_called_once_with("chat-title", "Image editing", tasks.PLACEHOLDER_CHAT_TITLES)
    emit.assert_awaited_once_with({"type": "chat:title", "data": "Image editing"})


def test_image_title_retry_uses_doubao_and_corrects_output_format():
    request = _request({
        "image": {"id": "image", "info": {"meta": {"capabilities": {"is_image_model": True}}}},
        TITLE_MODEL: {"id": TITLE_MODEL, "owned_by": "openai"},
    })
    request.app.state.config.TASK_MODEL = "title-model"
    completion = AsyncMock(return_value={"choices": [{"message": {"content": '{"title":"画猫图片创作"}'}}]})
    with patch.object(openai, "generate_chat_completion", completion):
        result = asyncio.run(tasks.generate_title(
            request,
            {"model": "image", "messages": [{"role": "user", "content": "画一只猫"}], "title_retry": True},
            SimpleNamespace(id="owner"),
        ))
    payload = completion.await_args.args[1]
    assert payload["model"] == TITLE_MODEL
    assert payload["thinking"] == {"type": "disabled"}
    assert payload["stream"] is False
    assert payload["response_format"] == {"type": "json_object"}
    assert "name the subject" in payload["messages"][0]["content"]
    assert "画一只猫" in payload["messages"][1]["content"]
    assert "previous attempt" in payload["messages"][-1]["content"]
    assert tasks._title_from_response(result) == "画猫图片创作"


@pytest.mark.parametrize("chat_model", [None, "unregistered-client-model", "image"])
def test_manual_title_endpoint_does_not_depend_on_the_chat_catalog(chat_model):
    app = FastAPI()
    app.include_router(tasks.router)
    app.state.config = _request({}).app.state.config
    app.dependency_overrides[tasks.get_verified_user] = lambda: SimpleNamespace(id="owner", role="user")
    completion = AsyncMock(return_value={"choices": [{"message": {"content": '{"title":"Gardening notes"}'}}]})
    with patch.object(openai, "generate_chat_completion", completion), TestClient(app) as client:
        response = client.post("/title/completions", json={
            "model": chat_model, "messages": [{"role": "user", "content": "How do I grow tomatoes?"}]
        })
    assert response.status_code == 200
    assert tasks._title_from_response(response.json()) == "Gardening notes"
    assert completion.await_args.args[1]["model"] == TITLE_MODEL


@pytest.mark.parametrize("failure", [TimeoutError(), HTTPException(status_code=503, detail="unavailable")])
def test_transient_title_failure_retries_before_persisting(failure):
    generate = AsyncMock(side_effect=[failure, {"choices": [{"message": {"content": '{"title":"画猫图片创作"}'}}]}])
    with (
        patch.object(tasks, "generate_title", generate),
        patch.object(tasks.Chats, "update_chat_title_if_current_in", return_value=SimpleNamespace(title="画猫图片创作")),
    ):
        title = asyncio.run(tasks.generate_and_persist_title(
            _request({}), SimpleNamespace(id="owner"), chat_id="chat-title", model_id="image",
            messages=[{"role": "user", "content": "画一只猫"}],
        ))
    assert title == "画猫图片创作"
    assert generate.await_count == 2


def test_title_model_retains_its_output_budget_and_disables_thinking():
    models = {
        "chat-model": {"id": "chat-model", "owned_by": "openai"},
        TITLE_MODEL: {
            "id": TITLE_MODEL,
            "owned_by": "openai",
            "info": {"params": {"max_tokens": 77}},
        },
    }
    request = _request(models)
    request.app.state.config.TASK_MODEL = "title-model"
    request.app.state.config.TITLE_GENERATION_PROMPT_TEMPLATE = "{{MESSAGES}}"
    completion = AsyncMock(return_value={"choices": []})

    with (
        patch(
            "open_webui.routers.openai.generate_chat_completion",
            completion,
        ),
    ):
        asyncio.run(
            tasks.generate_title(
                request,
                {"model": "chat-model", "messages": []},
                SimpleNamespace(email="user@example.com"),
            )
        )

    payload = completion.await_args.args[1]
    assert payload["model"] == TITLE_MODEL
    assert payload["max_tokens"] == 128
    assert payload["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in payload
    assert "max_completion_tokens" not in payload


@pytest.mark.parametrize("connection_type", ["local", "external"])
def test_title_model_is_shared_across_connection_types(connection_type):
    models = {
        "chat-model": {
            "id": "chat-model",
            "owned_by": "openai",
            "connection_type": connection_type,
            "info": {"params": {"max_tokens": 64}},
        },
        TITLE_MODEL: {"id": TITLE_MODEL, "owned_by": "openai"},
    }
    request = _request(models)
    request.app.state.config.TASK_MODEL = "title-model"
    request.app.state.config.TITLE_GENERATION_PROMPT_TEMPLATE = "{{MESSAGES}}"
    completion = AsyncMock(return_value={"choices": []})

    with (
        patch(
            "open_webui.routers.openai.generate_chat_completion",
            completion,
        ),
    ):
        asyncio.run(
            tasks.generate_title(
                request,
                {"model": "chat-model", "messages": []},
                SimpleNamespace(email="user@example.com"),
            )
        )

    payload = completion.await_args.args[1]
    assert payload["model"] == TITLE_MODEL
    assert payload["max_tokens"] == 128
    assert "max_completion_tokens" not in payload


def _managed_title_provider(monkeypatch):
    managed_id = native_id = TITLE_MODEL
    user = SimpleNamespace(id="title-user", role="user")
    model = ModelModel(
        id=managed_id,
        name=managed_id,
        user_id=user.id,
        base_model_id=None,
        params={},
        meta={},
        is_active=True,
        created_at=1,
        updated_at=1,
    )
    request = _request({
        "chat-model": {"id": "chat-model", "owned_by": "openai"},
        managed_id: {
            "id": managed_id,
            "owned_by": "openai",
            "urlIdx": 0,
            "catalogModelId": native_id,
            "info": model.model_dump(),
        },
    })
    request.app.state.OPENAI_MODELS = {
        native_id: {"id": native_id, "urlIdx": 0}
    }
    request.app.state.config = SimpleNamespace(
        **vars(request.app.state.config),
        OPENAI_API_BASE_URLS=["https://provider.test/v1"],
        OPENAI_API_KEYS=["test-key"],
        OPENAI_API_CONFIGS={
            "0": {
                "enable": True,
                "api_type": "openai",
                "models": {native_id: {"name": managed_id}},
            }
        },
    )
    request.app.state.config.TASK_MODEL = managed_id
    monkeypatch.setattr(openai, "BYPASS_MODEL_ACCESS_CONTROL", False)
    monkeypatch.setattr(openai, "check_credit_by_user_id", lambda **_kwargs: None)
    monkeypatch.setattr(openai.Models, "get_model_by_id", lambda _id: model)
    monkeypatch.setattr(openai.Groups, "get_groups_by_member_id", lambda _id: [])
    monkeypatch.setattr(openai.AccessGrants, "has_access", lambda **_kwargs: False)
    monkeypatch.setattr(openai, "get_all_models", AsyncMock())
    return request, user, model


@pytest.mark.parametrize("provider_name", ["Doubao Lite", "Upstream title model"])
@pytest.mark.parametrize("hidden", [False, True])
def test_native_title_uses_managed_doubao_route_and_persists_provider_output(
    monkeypatch, provider_name, hidden
):
    request, user, model = _managed_title_provider(monkeypatch)
    model.meta.hidden = hidden
    request.app.state.MODELS[model.id]["info"]["meta"]["hidden"] = hidden
    request.app.state.config.OPENAI_API_CONFIGS["0"]["models"][TITLE_MODEL][
        "name"
    ] = provider_name
    provider_response = {
        "model": "doubao-seed-2-1-lite-260915",
        "choices": [{"message": {"content": '{"title":"Invoice totals"}'}}],
    }
    response = SimpleNamespace(
        status=200,
        headers={"Content-Type": "application/json"},
        json=AsyncMock(return_value=provider_response),
    )
    send = AsyncMock(return_value=response)
    monkeypatch.setattr(
        openai.aiohttp, "ClientSession", lambda **_kwargs: SimpleNamespace(request=send)
    )
    monkeypatch.setattr(openai, "get_headers_and_cookies", AsyncMock(return_value=({}, None)))
    monkeypatch.setattr(openai, "cleanup_response", AsyncMock())
    credit = MagicMock()
    credit.return_value.__enter__.return_value.add_usage_to_resp.side_effect = (
        lambda response: response
    )
    monkeypatch.setattr(openai, "CreditDeduct", credit)
    persist = MagicMock(return_value=object())
    monkeypatch.setattr(tasks.Chats, "update_chat_title_if_current_in", persist)
    emit = AsyncMock()

    title = asyncio.run(
        tasks.generate_and_persist_title(
            request,
            user,
            chat_id="title-chat",
            model_id="chat-model",
            messages=[{"role": "user", "content": "Please total these invoices."}],
            event_emitter=emit,
        )
    )

    assert title == "Invoice totals"
    title_payload = json.loads(send.await_args.kwargs["data"])
    assert title_payload["messages"][0]["role"] == "system"
    assert "never answer or carry out" in title_payload["messages"][0]["content"]
    assert title_payload["response_format"] == {"type": "json_object"}
    assert title_payload["thinking"] == {"type": "disabled"}
    assert title_payload["stream"] is False
    assert send.await_args.kwargs["url"] == "https://provider.test/v1/chat/completions"
    assert title_payload["model"] == TITLE_MODEL
    assert credit.call_args.kwargs["model_id"] == model.id
    assert provider_response["model"] == "doubao-seed-2-1-lite-260915"
    assert persist.call_args.args[:2] == ("title-chat", "Invoice totals")
    emit.assert_awaited_once_with({"type": "chat:title", "data": "Invoice totals"})
    openai.get_all_models.assert_not_awaited()


def test_title_task_keeps_json_output_separate_from_ordinary_model_parameters(monkeypatch):
    request, user, model = _managed_title_provider(monkeypatch)
    model.params = type(model.params)(custom_params={
        "stream": True,
        "response_format": {"type": "text"},
        "stop": ["}"],
    })
    response = SimpleNamespace(
        status=200,
        headers={"Content-Type": "application/json"},
        json=AsyncMock(return_value={
            "choices": [{"message": {"content": '{"title":"Image editing"}'}}],
        }),
    )
    send = AsyncMock(return_value=response)
    monkeypatch.setattr(
        openai.aiohttp, "ClientSession", lambda **_kwargs: SimpleNamespace(request=send)
    )
    monkeypatch.setattr(openai, "get_headers_and_cookies", AsyncMock(return_value=({}, None)))
    monkeypatch.setattr(openai, "cleanup_response", AsyncMock())
    credit = MagicMock()
    credit.return_value.__enter__.return_value.add_usage_to_resp.side_effect = lambda response: response
    monkeypatch.setattr(openai, "CreditDeduct", credit)

    result = asyncio.run(tasks.generate_title(request, {"model": "chat-model"}, user))

    payload = json.loads(send.await_args.kwargs["data"])
    assert payload["stream"] is False
    assert payload["response_format"] == {"type": "json_object"}
    assert "stop" not in payload
    assert tasks._title_from_response(result) == "Image editing"


def test_native_title_keeps_model_access_checks(monkeypatch):
    request, user, model = _managed_title_provider(monkeypatch)
    model.user_id = "another-user"

    with pytest.raises(HTTPException) as raised:
        asyncio.run(tasks.generate_title(request, {"model": "chat-model"}, user))

    assert raised.value.status_code == 403
    openai.get_all_models.assert_not_awaited()


def test_native_title_rejects_a_disabled_cached_connection(monkeypatch):
    request, user, _model = _managed_title_provider(monkeypatch)
    request.app.state.config.OPENAI_API_CONFIGS["0"]["enable"] = False

    with pytest.raises(HTTPException) as raised:
        asyncio.run(tasks.generate_title(request, {"model": "chat-model"}, user))

    assert raised.value.status_code == 404
    openai.get_all_models.assert_not_awaited()


def test_native_title_rejects_an_inactive_cached_model(monkeypatch):
    request, user, model = _managed_title_provider(monkeypatch)
    model.is_active = False

    with pytest.raises(HTTPException) as raised:
        asyncio.run(tasks.generate_title(request, {"model": "chat-model"}, user))

    assert raised.value.status_code == 404
    openai.get_all_models.assert_not_awaited()


def test_native_title_loads_the_directory_before_the_first_model_request(monkeypatch):
    request, user, _model = _managed_title_provider(monkeypatch)
    request.app.state.MODELS = {}
    request.app.state.OPENAI_MODELS = {}
    request.app.state.config.OPENAI_API_CONFIGS["0"]["enable"] = False

    async def load_models(request, *, user):
        request.app.state.OPENAI_MODELS = {TITLE_MODEL: {"id": TITLE_MODEL, "urlIdx": 0}}

    load = AsyncMock(side_effect=load_models)
    monkeypatch.setattr(openai, "get_all_models", load)

    with pytest.raises(HTTPException) as raised:
        asyncio.run(tasks.generate_title(request, {"model": "chat-model"}, user))

    assert raised.value.status_code == 404
    load.assert_awaited_once()
    assert load.await_args.args[0].app is request.app
    assert load.await_args.kwargs == {"user": user}


def test_title_provider_state_is_separate_from_the_active_chat(monkeypatch):
    request = _request({"chat-model": {"id": "chat-model", "owned_by": "openai"}})
    request.state.metadata = {"agent_run_id": "active-run"}
    request.state.new_api_request_id = "chat-receipt"

    async def complete(title_request, *_args, **_kwargs):
        assert title_request.app is request.app
        assert not hasattr(title_request.state, "metadata")
        title_request.state.new_api_request_id = "title-receipt"
        return {"choices": [{"message": {"content": '{"title":"Image editing"}'}}]}

    monkeypatch.setattr(openai, "generate_chat_completion", complete)
    result = asyncio.run(tasks.generate_title(request, {"model": "chat-model"}, SimpleNamespace(id="user-a")))
    assert tasks._title_from_response(result) == "Image editing"
    assert request.state.metadata == {"agent_run_id": "active-run"}
    assert request.state.new_api_request_id == "chat-receipt"


def test_title_billing_records_only_settled_new_api_quota():
    recorded = []
    response = {
        "id": "title-response",
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "new_api_request_id": "request-title",
            "new_api_billing_source": "new_api",
            "new_api_quota": 250,
            "new_api_quota_per_unit": 500000,
            "total_cost": 0.0005,
            "total_price": 0.0005,
        },
    }

    with (
        patch.object(
            tasks.Agents,
            "list_runs",
            return_value=[SimpleNamespace(id="run-title")],
        ),
        patch.object(
            tasks.Agents,
            "record_usage",
            side_effect=lambda **kwargs: recorded.append(kwargs),
        ),
    ):
        asyncio.run(
            tasks._record_title_billing(
                response,
                user_id="user-title",
                chat_id="chat-title",
                model_id="model-title",
            )
        )

    assert len(recorded) == 1
    assert recorded[0]["cost"] == {
        "new_api_quota": 250,
        "new_api_quota_per_unit": 500000,
        "new_api_request_id": "request-title",
        "new_api_billing_source": "new_api",
        "total_cost": 0.0005,
        "total_price": 0.0005,
    }
    assert recorded[0]["provider_usage"]["wanglab_request_purpose"] == "session-title"


def test_title_billing_persists_pending_receipt_without_estimated_cost():
    recorded = []
    wakes = []
    response = {
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "new_api_request_id": "request-title-pending",
            "new_api_billing_source": "new_api",
            "new_api_billing_pending": True,
            "total_cost": 999,
            "total_price": 999,
        }
    }

    with (
        patch.object(
            tasks.Agents,
            "list_runs",
            return_value=[SimpleNamespace(id="run-title")],
        ),
        patch.object(
            tasks.Agents,
            "record_usage",
            side_effect=lambda **kwargs: recorded.append(kwargs),
        ),
        patch(
            "open_webui.routers.agents._wake_pending_relay_reconcile",
            side_effect=lambda: wakes.append(True),
        ),
    ):
        asyncio.run(
            tasks._record_title_billing(
                response,
                user_id="user-title",
                chat_id="chat-title",
                model_id="model-title",
            )
        )

    assert len(recorded) == 1
    assert recorded[0]["cost"] == {}
    assert recorded[0]["provider_usage"]["new_api_billing_pending"] is True
    assert "total_cost" not in recorded[0]["provider_usage"]
    assert "total_price" not in recorded[0]["provider_usage"]
    assert wakes == [True]


def test_title_never_falls_back_to_the_chat_or_legacy_configured_model(monkeypatch):
    request, user, model = _managed_title_provider(monkeypatch)
    request.app.state.config.TASK_MODEL = "chat-model"
    request.app.state.OPENAI_MODELS.pop(TITLE_MODEL)
    request.app.state.MODELS.pop(TITLE_MODEL)
    request.app.state.OPENAI_MODELS["chat-model"] = {"id": "chat-model", "urlIdx": 0}
    monkeypatch.setattr(openai.Models, "get_model_by_id", lambda model_id: model if model_id == TITLE_MODEL else None)
    send = MagicMock()
    monkeypatch.setattr(openai.aiohttp, "ClientSession", send)

    with pytest.raises(HTTPException) as raised:
        asyncio.run(tasks.generate_title(request, {"model": "chat-model"}, user))

    assert raised.value.status_code == 404
    send.assert_not_called()


def test_branch_of_an_unnamed_chat_stays_unnamed_for_auto_titling():
    from open_webui.utils.chat_titles import PLACEHOLDER_CHAT_TITLES, next_branch_title

    assert next_branch_title("New Chat", ["New Chat - (1)"]) in PLACEHOLDER_CHAT_TITLES
    assert next_branch_title("新对话", []) in PLACEHOLDER_CHAT_TITLES
    assert next_branch_title("Report", ["Report - (1)"]) == "Report - (2)"
