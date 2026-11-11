import copy
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture
def provider_config_module(monkeypatch):
    config_module = ModuleType("open_webui.config")
    config_module.get_config = lambda: {}
    config_module.save_config = lambda _config: None
    monkeypatch.setitem(sys.modules, "open_webui.config", config_module)

    path = (
        Path(__file__).resolve().parents[4]
        / "wangh"
        / "runtime"
        / "ensure-provider-config.py"
    )
    spec = importlib.util.spec_from_file_location("candidate_provider_config", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_split_deepseek_uses_existing_chat_connection_idempotently(
    provider_config_module,
):
    configs = {
        "1": {
            "enable": True,
            "api_type": "anthropic",
            "model_ids": [
                "Deepseek v4 flash;deepseek-v4-flash",
                "Claude opus 4.8;claude-opus-4-8",
            ],
        },
        "4": {
            "enable": True,
            "api_type": "openai",
            "model_ids": ["Existing Chat;existing-chat"],
        },
    }
    keys = ["key"] * 5
    urls = ["https://new-api.test/v1"] * 5

    assert provider_config_module._split_deepseek_connection(configs, keys, urls)
    assert configs["1"]["model_ids"] == ["Claude opus 4.8;claude-opus-4-8"]
    assert configs["4"]["models"] == [
        "Existing Chat;existing-chat",
        {
            "id": "deepseek-v4-flash",
            "name": "Deepseek v4 flash",
            "provider_family": "deepseek",
            "catalogProvider": "deepseek",
        },
    ]
    snapshot = copy.deepcopy(configs)

    assert not provider_config_module._split_deepseek_connection(configs, keys, urls)
    assert configs == snapshot


def test_structured_deepseek_preserves_alias_and_native_id(provider_config_module):
    entry = provider_config_module._entry_with_metadata(
        {
            "id": "Managed DeepSeek",
            "name": "DeepSeek V4 Pro",
            "model": "deepseek-v4-pro",
            "provider_family": "legacy",
            "protocol": "anthropic-messages",
        }
    )

    assert entry == {
        "id": "deepseek-v4-pro",
        "name": "DeepSeek V4 Pro",
        "provider_family": "deepseek",
        "catalogProvider": "deepseek",
    }


@pytest.mark.parametrize("api_type", ["responses", "openai", "openai-responses"])
@pytest.mark.parametrize("native_id", ["gemini-4-argon", "gemini-4-carbon"])
def test_gemini_retires_openai_routes_without_using_display_names(
    provider_config_module, api_type, native_id,
):
    configs = {
        "2": {
            "api_type": api_type,
            "models": [
                {"id": native_id, "name": "Managed Gemini",
                 "catalogProvider": "google", "contextWindow": 1000000},
                {"id": "gpt-6-sol", "name": "Gemini display label"},
            ],
        },
        "3": {"api_type": "gemini", "models": ["Flash;gemini-3.8-flash"]},
    }
    keys, urls = ["key"] * 4, ["https://gateway.test/v1"] * 4

    assert provider_config_module._split_gemini_connection(configs, keys, urls)
    assert configs["2"]["models"] == [{"id": "gpt-6-sol", "name": "Gemini display label"}]
    assert configs["3"]["models"] == [
        "Flash;gemini-3.8-flash",
        {"id": native_id, "name": "Managed Gemini",
         "catalogProvider": "google", "provider_family": "google", "contextWindow": 1000000},
    ]
    snapshot = copy.deepcopy(configs)
    assert not provider_config_module._split_gemini_connection(configs, keys, urls)
    assert configs == snapshot


def test_gemini_moves_model_maps_and_legacy_aliases_to_a_new_native_slot(
    provider_config_module,
):
    configs = {
        "0": {"api_type": "openai", "models": {
            "gemini-4-argon": {"name": "Argon", "api": "openai-responses"},
            "gpt-6-sol": {"name": "GPT"},
        }},
        "1": {"api_type": "responses", "model_ids": ["Flash;gemini-3.8-flash"]},
    }
    keys, urls = ["key"] * 2, ["https://gateway.test/v1"] * 2

    assert provider_config_module._split_gemini_connection(configs, keys, urls)
    assert configs["0"]["models"] == {"gpt-6-sol": {"name": "GPT"}}
    assert configs["1"]["model_ids"] == []
    assert configs["2"]["api_type"] == "gemini"
    assert configs["2"]["models"] == [
        {"id": "gemini-4-argon", "name": "Argon", "provider_family": "google", "catalogProvider": "google"},
        {"id": "gemini-3.8-flash", "name": "Flash", "provider_family": "google", "catalogProvider": "google"},
    ]
    assert keys == ["key"] * 3
    assert urls == ["https://gateway.test/v1"] * 3


def test_split_does_not_duplicate_a_model_keyed_by_its_display_alias(provider_config_module):
    configs = {
        "0": {"api_type": "openai", "models": {"gemini-3.8-flash": {"name": "Flash"}}},
        "1": {"api_type": "gemini", "models": {
            "Gemini Flash": {"model": "gemini-3.8-flash", "name": "Gemini Flash"},
        }},
    }
    keys, urls = ["key"] * 2, ["https://gateway.test/v1"] * 2

    assert provider_config_module._split_gemini_connection(configs, keys, urls)
    assert configs["0"]["models"] == {}
    assert configs["1"]["models"] == {
        "Gemini Flash": {"model": "gemini-3.8-flash", "name": "Gemini Flash"},
    }
    snapshot = copy.deepcopy(configs)
    configs["0"]["models"]["gemini-3.8-flash"] = {"name": "Flash"}
    assert provider_config_module._split_gemini_connection(configs, keys, urls)
    assert configs == snapshot


def test_split_extends_slot_arrays_to_new_connection(provider_config_module):
    configs = {
        "3": {
            "enable": True,
            "api_type": "anthropic",
            "model_ids": ["Deepseek v4 pro;deepseek-v4-pro"],
        }
    }
    keys = ["key"]
    urls = ["https://new-api.test/v1"]

    assert provider_config_module._split_deepseek_connection(configs, keys, urls)
    assert configs["4"]["api_type"] == "openai"
    assert len(keys) == 5
    assert len(urls) == 5
    assert keys == ["key"] * 5
    assert urls == ["https://new-api.test/v1"] * 5


def test_legacy_rows_get_catalog_identity_from_native_id_only(provider_config_module):
    configs = {
        "1": {
            "api_type": "responses",
            "model_ids": [
                "China OpenAI;gpt-5.6",
                "Some Grok;grok-4.5",
                "Unclassified;vendor-latest",
            ],
        },
        "2": {
            "api_type": "gemini",
            "models": ["Internal Name;gemini-3.6-flash"],
        },
    }

    assert provider_config_module._annotate_legacy_connection_models(configs)
    assert configs["1"]["model_ids"][0] == {
        "id": "gpt-5.6",
        "name": "China OpenAI",
        "provider_family": "openai",
        "catalogProvider": "openai",
    }
    assert configs["1"]["model_ids"][1]["catalogProvider"] == "xai"
    assert configs["1"]["model_ids"][2] == "Unclassified;vendor-latest"
    assert configs["2"]["models"][0]["catalogProvider"] == "google"


def test_split_deepseek_supports_model_maps_and_blank_chat_protocol(
    provider_config_module,
):
    configs = {
        "1": {
            "api_type": "anthropic",
            "models": {
                "deepseek-v4-flash": {"name": "DeepSeek V4 Flash"},
                "claude-sonnet-4-6": {"name": "Claude Sonnet 4.6"},
            },
        },
        "2": {
            "enable": True,
            "models": {"existing-chat": {"name": "Existing Chat"}},
        },
    }
    keys = ["key"] * 3
    urls = ["https://new-api.test/v1"] * 3

    assert provider_config_module._split_deepseek_connection(configs, keys, urls)
    assert configs["1"]["models"] == {
        "claude-sonnet-4-6": {"name": "Claude Sonnet 4.6"}
    }
    assert configs["2"]["api_type"] == "openai"
    assert configs["2"]["models"] == {
        "existing-chat": {"name": "Existing Chat"},
        "deepseek-v4-flash": {
            "name": "DeepSeek V4 Flash",
            "provider_family": "deepseek",
            "catalogProvider": "deepseek",
        },
    }


def test_blank_chat_protocol_gets_deepseek_catalog_identity(provider_config_module):
    configs = {
        "0": {"models": ["DeepSeek V4 Flash;deepseek-v4-flash"]},
    }

    assert provider_config_module._annotate_legacy_connection_models(configs)
    assert configs["0"]["models"] == [
        {
            "id": "deepseek-v4-flash",
            "name": "DeepSeek V4 Flash",
            "provider_family": "deepseek",
            "catalogProvider": "deepseek",
        }
    ]


@pytest.mark.parametrize("models", [
    {"existing-chat": {"name": "Existing Chat"}},
    {"deepseek-flash": {"name": "Deepseek flash"}},
])
def test_startup_preserves_administrator_catalog(provider_config_module, models):
    configs = {"0": {"enable": True, "api_type": "openai", "models": models}}
    snapshot = copy.deepcopy(configs)
    keys = ["key"]
    urls = ["https://new-api.test/v1"]

    assert not provider_config_module._split_deepseek_connection(configs, keys, urls)
    assert configs == snapshot


def test_legacy_migration_never_uses_display_name_or_tags(provider_config_module):
    configs = {
        "1": {
            "api_type": "responses",
            "models": [
                {"id": "vendor-latest", "name": "GPT Compatible", "family": "OpenAI"}
            ],
        }
    }

    assert not provider_config_module._annotate_legacy_connection_models(configs)
    assert configs["1"]["models"][0]["id"] == "vendor-latest"


def test_redis_mirror_is_replaced_with_migrated_openai_config(
    provider_config_module, monkeypatch
):
    writes = []

    class Pipeline:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def set(self, key, value):
            writes.append((key, value))

        def execute(self):
            writes.append(("execute", None))

    class Client:
        def pipeline(self, *, transaction):
            assert transaction is True
            return Pipeline()

        def close(self):
            writes.append(("close", None))

    redis_module = ModuleType("redis")
    redis_module.Redis = type(
        "Redis",
        (),
        {
            "from_url": staticmethod(
                lambda url, *, decode_responses: (
                    Client()
                    if url == "redis://candidate:6379/0" and decode_responses is True
                    else None
                )
            )
        },
    )
    monkeypatch.setitem(sys.modules, "redis", redis_module)
    monkeypatch.setenv("REDIS_URL", "redis://candidate:6379/0")
    monkeypatch.setenv("REDIS_KEY_PREFIX", "candidate")

    provider_config_module._sync_openai_redis_config(
        {
            "api_base_urls": ["https://new-api.test/v1"],
            "api_keys": ["secret"],
            "api_configs": {
                "0": {
                    "api_type": "openai",
                    "models": [
                        {
                            "id": "deepseek-v4-flash",
                            "catalogProvider": "deepseek",
                        }
                    ],
                }
            },
        }
    )

    payloads = {key: json for key, json in writes if json is not None}
    assert set(payloads) == {
        "candidate:config:OPENAI_API_BASE_URLS",
        "candidate:config:OPENAI_API_KEYS",
        "candidate:config:OPENAI_API_CONFIGS",
    }
    assert '"protocol"' not in payloads["candidate:config:OPENAI_API_CONFIGS"]
    assert writes[-2:] == [("execute", None), ("close", None)]
