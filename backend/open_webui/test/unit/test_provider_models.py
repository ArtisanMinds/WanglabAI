from open_webui.utils.provider_models import (
    build_connection_model_entries,
    connection_model_source,
    has_configured_connection_models,
    parse_connection_model_entry,
    resolve_connection_model,
)


def test_openai_alias_entry_keeps_display_name_and_routes_to_provider_id():
    entry = parse_connection_model_entry("", "ChatGPT 4o;gpt-4o")

    assert entry == {
        "provider": "",
        "display_name": "ChatGPT 4o",
        "id": "ChatGPT 4o",
        "name": "ChatGPT 4o",
        "provider_family": "chatgpt",
        "model": "gpt-4o",
    }


def test_single_model_entry_remains_a_direct_provider_id():
    entry = parse_connection_model_entry("", "gpt-4o")

    assert entry["id"] == "gpt-4o"
    assert entry["model"] == "gpt-4o"


def test_structured_models_use_stable_provider_ids_and_display_names():
    config = {
        "api_type": "responses",
        "models": {
            "gpt-5.6": {"name": "ChatGPT 5.6", "family": "openai"},
            "grok-4.6": {"name": "Grok 4.6"},
        },
        "model_ids": ["Ignored legacy alias;ignored-model"],
    }

    assert build_connection_model_entries(config) == [
        {
            "provider": "responses",
            "display_name": "ChatGPT 5.6",
            "id": "ChatGPT 5.6",
            "name": "ChatGPT 5.6",
            "provider_family": "openai",
            "model": "gpt-5.6",
        },
        {
            "provider": "responses",
            "display_name": "Grok 4.6",
            "id": "Grok 4.6",
            "name": "Grok 4.6",
            "provider_family": "grok",
            "model": "grok-4.6",
        },
    ]
    assert connection_model_source(config) is config["models"]
    assert has_configured_connection_models(config) is True


def test_structured_model_resolution_is_case_insensitive_and_does_not_switch_by_effort():
    models = {
        "claude-sonnet-4-6": {
            "name": "Claude Sonnet 4.6",
            "variants": {"high": {"model": "forbidden-reasoner-alias"}},
        }
    }

    entry = resolve_connection_model("anthropic", models, "CLAUDE SONNET 4.6")

    assert entry["model"] == "claude-sonnet-4-6"
    assert "variants" not in entry


def test_legacy_model_list_remains_read_compatible():
    config = {
        "api_type": "anthropic",
        "model_ids": ["Claude Haiku 4.5;claude-haiku-4-5"],
    }

    assert build_connection_model_entries(config)[0]["model"] == "claude-haiku-4-5"
    assert has_configured_connection_models(config) is True
