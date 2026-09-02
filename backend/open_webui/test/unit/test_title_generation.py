import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from open_webui.routers import tasks
from open_webui.utils.task import get_task_model_id, parse_generated_title


def _request(models):
    state = SimpleNamespace(MODELS=models, OPENAI_MODELS=dict(models))
    return SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace())


def test_task_config_reads_persisted_paths():
    values = {
        "task.model.default": "local-title",
        "task.model.external": "external-title",
        "task.title.enable": False,
        "task.title.prompt_template": "Title: {{MESSAGES}}",
    }

    with patch.object(tasks, "get_config_value", side_effect=values.get):
        config = asyncio.run(tasks.get_task_config(SimpleNamespace()))

    assert config == {
        "TASK_MODEL": "local-title",
        "TASK_MODEL_EXTERNAL": "external-title",
        "ENABLE_TITLE_GENERATION": False,
        "TITLE_GENERATION_PROMPT_TEMPLATE": "Title: {{MESSAGES}}",
    }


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


def test_external_title_uses_external_task_model_and_max_tokens():
    models = {
        "chat-model": {"id": "chat-model", "owned_by": "openai"},
        "title-model": {
            "id": "title-model",
            "owned_by": "openai",
            "info": {"params": {"max_tokens": 77}},
        },
    }
    values = {
        "task.title.enable": True,
        "task.model.default": "local-title",
        "task.model.external": "title-model",
        "task.title.prompt_template": "{{MESSAGES}}",
    }
    completion = AsyncMock(return_value={"choices": []})

    with (
        patch.object(tasks, "get_config_value", side_effect=values.get),
        patch(
            "open_webui.routers.openai.generate_chat_completion",
            completion,
        ),
    ):
        asyncio.run(
            tasks.generate_title(
                _request(models),
                {"model": "chat-model", "messages": []},
                SimpleNamespace(email="user@example.com"),
            )
        )

    payload = completion.await_args.args[1]
    assert payload["model"] == "title-model"
    assert payload["max_tokens"] == 77
    assert "max_completion_tokens" not in payload


def test_ollama_title_uses_max_tokens_without_cross_connection_fallback():
    models = {
        "ollama-model": {
            "id": "ollama-model",
            "owned_by": "ollama",
            "connection_type": "local",
            "info": {"params": {"max_tokens": 64}},
        },
        "external-title": {"id": "external-title", "owned_by": "openai"},
    }
    values = {
        "task.title.enable": True,
        "task.model.default": "",
        "task.model.external": "external-title",
        "task.title.prompt_template": "{{MESSAGES}}",
    }
    completion = AsyncMock(return_value={"choices": []})

    with (
        patch.object(tasks, "get_config_value", side_effect=values.get),
        patch(
            "open_webui.routers.openai.generate_chat_completion",
            completion,
        ),
    ):
        asyncio.run(
            tasks.generate_title(
                _request(models),
                {"model": "ollama-model", "messages": []},
                SimpleNamespace(email="user@example.com"),
            )
        )

    payload = completion.await_args.args[1]
    assert payload["model"] == "ollama-model"
    assert payload["max_tokens"] == 64
    assert "max_completion_tokens" not in payload
    assert (
        get_task_model_id("ollama-model", "", "external-title", models)
        == "ollama-model"
    )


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
