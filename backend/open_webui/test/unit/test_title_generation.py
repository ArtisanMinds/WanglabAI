import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from open_webui.routers import tasks
from open_webui.utils.task import get_task_model_id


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
