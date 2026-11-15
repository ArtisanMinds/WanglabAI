import pytest

from open_webui.utils.provider_models import (
    build_connection_model_entries,
    connection_model_source,
    has_configured_connection_models,
    parse_connection_model_entry,
    resolve_connection_model,
)


def test_exact_id_wins_over_an_earlier_display_alias():
    models = {"model-a": {"name": "model-b"}, "model-b": {"name": "Model B"}}
    assert resolve_connection_model("responses", models, "model-b")["model"] == "model-b"


def test_connection_protocol_alias_keeps_the_original_model_and_limits():
    entry = parse_connection_model_entry("anthropic-messages", {
        "id": "vendor-sonnet", "name": "Internal", "contextWindow": 200000, "maxTokens": 64000
    })
    assert entry["provider"] == "anthropic"
    assert entry["id"] == entry["model"] == "vendor-sonnet"
    assert entry["contextWindow"] == 200000
    assert entry["maxTokens"] == 64000


def test_legacy_alias_does_not_infer_provider_from_display_name():
    entry = parse_connection_model_entry("", "China OpenAI;gpt-4o")

    assert entry == {
        "provider": "",
        "display_name": "China OpenAI",
        "id": "China OpenAI",
        "name": "China OpenAI",
        "provider_family": "",
        "model": "gpt-4o",
    }


def test_single_model_entry_remains_a_direct_provider_id():
    entry = parse_connection_model_entry("", "gpt-4o")

    assert entry["id"] == "gpt-4o"
    assert entry["model"] == "gpt-4o"


@pytest.mark.parametrize("model_id", ["doubao-seed-2.1-pro", "Doubao 2.0 pro", "seedream-5-pro"])
def test_doubao_model_namespace_supplies_provider_family_without_connection_metadata(model_id):
    structured = parse_connection_model_entry("openai", {"id": model_id})
    legacy = parse_connection_model_entry("openai", model_id)

    assert structured["provider_family"] == "doubao"
    assert structured["catalogProvider"] == "doubao"
    assert legacy["provider_family"] == "doubao"


def test_doubao_namespace_overrides_stale_openai_catalog_provider():
    entry = parse_connection_model_entry("openai", {
        "id": "doubao-seed-2.1-pro", "catalogProvider": "openai", "family": "openai",
    })
    assert entry["catalogProvider"] == "doubao"
    assert entry["provider_family"] == "doubao"


def test_structured_models_use_stable_provider_ids_and_display_names():
    config = {
        "api_type": "responses",
        "models": {
            "gpt-5.6": {"name": "ChatGPT 5.6", "family": "openai"},
            "grok-4.6": {"name": "Grok 4.6", "catalogProvider": "xai"},
        },
        "model_ids": ["Ignored legacy alias;ignored-model"],
    }

    assert build_connection_model_entries(config) == [
        {
            "provider": "responses",
            "display_name": "ChatGPT 5.6",
            "id": "gpt-5.6",
            "name": "ChatGPT 5.6",
            "provider_family": "openai",
            "model": "gpt-5.6",
        },
        {
            "provider": "responses",
            "display_name": "Grok 4.6",
            "id": "grok-4.6",
            "name": "Grok 4.6",
            "provider_family": "xai",
            "model": "grok-4.6",
            "catalogProvider": "xai",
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

    entry = build_connection_model_entries(config)[0]
    assert entry["model"] == "claude-haiku-4-5"
    assert entry["provider_family"] == "anthropic"
    assert has_configured_connection_models(config) is True


def test_structured_catalog_provider_is_canonical_and_not_derived_from_label():
    entry = parse_connection_model_entry(
        "openai",
        {
            "id": "deepseek-v4-flash",
            "name": "China OpenAI",
            "catalog_provider": "deepseek-official",
        },
    )

    assert entry["provider_family"] == "deepseek"
    assert entry["catalogProvider"] == "deepseek"
    assert "catalog_provider" not in entry


def test_legacy_zhipu_manufacturer_is_canonicalized_to_zai_without_changing_api_format():
    entry = parse_connection_model_entry(
        "openai", {"id": "glm-5.3-flash", "catalogProvider": "zhipu"}
    )
    assert entry["provider"] == "openai"
    assert entry["catalogProvider"] == "zai"
    assert entry["provider_family"] == "zai"


@pytest.mark.parametrize("family,provider", [
    ("kimi", "moonshotai"), ("glm", "zai"),
    ("doubao", "doubao"), ("volcengine", "doubao"), ("bytedance", "doubao"),
])
def test_completions_family_is_independent_of_connection_protocol(family, provider):
    entry = parse_connection_model_entry(
        "openai", {"id": "exact-upstream-id", "family": family, "owned_by": "openai"}
    )
    assert entry["provider"] == "openai"
    assert entry["provider_family"] == provider
    assert entry["model"] == "exact-upstream-id"


def test_structured_model_keeps_explicit_context_window():
    entry = parse_connection_model_entry(
        "openai",
        {
            "id": "deepseek-v4-flash",
            "name": "DeepSeek-V4-Flash",
            "catalogProvider": "deepseek",
            "contextWindow": 1_000_000,
        },
    )

    assert entry["model"] == "deepseek-v4-flash"
    assert entry["contextWindow"] == 1_000_000


def test_structured_model_keeps_explicit_output_limit():
    entry = parse_connection_model_entry(
        "responses",
        {
            "id": "gpt-5.6",
            "name": "GPT 5.6",
            "maxTokens": 128_000,
        },
    )

    assert entry["maxTokens"] == 128_000


def test_structured_model_uses_its_connection_protocol():
    entry = parse_connection_model_entry(
        "responses",
        {
            "id": "gpt-5.6",
            "name": "GPT 5.6",
            "protocol": "anthropic-messages",
        },
    )

    assert entry["provider"] == "responses"
    assert "protocol" not in entry


def test_unknown_family_label_is_not_treated_as_provider_identity():
    entry = parse_connection_model_entry(
        "responses",
        {
            "id": "vendor-latest",
            "name": "China OpenAI",
            "family": "China",
        },
    )

    assert entry["provider_family"] == ""
    assert "catalogProvider" not in entry


def test_legacy_gemini_family_comes_from_protocol_not_label():
    entry = parse_connection_model_entry(
        "gemini", "Internal Production;gemini-3.7-flash"
    )

    assert entry["provider_family"] == "google"
