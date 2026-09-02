"""DSH provider protocol contract tests.

The provider's native wire format is owned by DSH's pi-ai adapter. WangH
only supplies the authenticated relay and provider billing boundary.
"""

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils.agent_runtime import (
    UnsupportedModelProtocol,
    dsh_search_route_claims,
    normalize_dsh_protocol,
    provider_family_for_model,
    protocol_for_model,
)
from open_webui.utils.harness_runtime import _harness_protocol


def test_protocol_selection_covers_chat_responses_messages_and_gemini():
    assert protocol_for_model({"api_type": "openai"}) == "openai-completions"
    assert protocol_for_model({"api_type": "responses"}) == "openai-responses"
    assert protocol_for_model({"api_type": "anthropic"}) == "anthropic-messages"
    assert protocol_for_model({"api_type": "gemini"}) == "google-generative-ai"


def test_dsh_profile_normalizes_legacy_protocol_aliases():
    assert _harness_protocol("openai-completions") == "openai-completions"
    assert _harness_protocol("openai-responses") == "openai-responses"
    assert _harness_protocol("anthropic-messages") == "anthropic-messages"
    assert _harness_protocol("google-generative-ai") == "google-generative-ai"
    # Legacy durable rows are still accepted and normalized at relay time.
    assert _harness_protocol("gemini-content") == "google-generative-ai"
    assert _harness_protocol("responses") == "openai-responses"
    assert _harness_protocol("anthropic") == "anthropic-messages"


def test_dsh_profile_rejects_unknown_legacy_rows_instead_of_downgrading():
    # Recovery must not silently change an old provider row into an OpenAI
    # profile. That would alter DSH's wire, cache, tool, and usage semantics.
    with pytest.raises(UnsupportedModelProtocol, match="not supported"):
        _harness_protocol("mix_think")


def test_protocol_selection_reads_nested_model_metadata():
    assert (
        protocol_for_model({"openai": {"api_type": "responses"}}) == "openai-responses"
    )
    assert (
        protocol_for_model({"info": {"meta": {"api_type": "anthropic"}}})
        == "anthropic-messages"
    )


def test_deepseek_catalog_identity_uses_official_chat_completions_adapter():
    assert (
        protocol_for_model({"provider_family": "deepseek", "api_type": "anthropic"})
        == "openai-completions"
    )
    assert (
        protocol_for_model(
            {"catalogProvider": "deepseek-official", "api_type": "responses"}
        )
        == "openai-completions"
    )


def test_connection_protocol_still_owns_non_deepseek_models():
    assert (
        protocol_for_model({"provider_family": "chatgpt", "api_type": "openai"})
        == "openai-completions"
    )


def test_protocol_selection_keeps_dsh_native_names_and_common_aliases():
    native = (
        "openai-completions",
        "openai-responses",
        "anthropic-messages",
        "google-generative-ai",
    )
    for protocol in native:
        assert protocol_for_model({"api_type": protocol}) == protocol

    assert protocol_for_model({"api_type": "chat-completions"}) == "openai-completions"
    assert protocol_for_model({"api_type": "openai_response"}) == "openai-responses"
    assert protocol_for_model({"api_type": "anthropic_message"}) == "anthropic-messages"
    assert protocol_for_model({"api_type": "gemini-content"}) == "google-generative-ai"


def test_explicit_dsh_protocol_takes_precedence_over_legacy_api_type():
    assert (
        protocol_for_model({"protocol": "google-generative-ai", "api_type": "openai"})
        == "google-generative-ai"
    )
    assert (
        protocol_for_model(
            {"api_type": "openai", "info": {"meta": {"protocol": "anthropic-messages"}}}
        )
        == "anthropic-messages"
    )
    assert (
        protocol_for_model(
            {
                "protocol": "openai-completions",
                "provider_family": "chatgpt",
                "api_type": "responses",
            }
        )
        == "openai-completions"
    )


def test_blank_protocol_defaults_to_openai_compatible_dsh_adapter():
    assert protocol_for_model({}) == "openai-completions"
    assert normalize_dsh_protocol(None) == "openai-completions"
    assert normalize_dsh_protocol("  ") == "openai-completions"


@pytest.mark.parametrize(
    "protocol",
    (
        "mix_think",
        "bedrock-converse-stream",
        "azure-openai-responses",
        "not-a-real-provider",
    ),
)
def test_unknown_explicit_protocol_never_falls_back_to_openai(protocol):
    with pytest.raises(UnsupportedModelProtocol, match="not supported"):
        protocol_for_model({"api_type": protocol})

    with pytest.raises(UnsupportedModelProtocol, match="not supported"):
        normalize_dsh_protocol(protocol)


@pytest.mark.parametrize(
    (
        "run_protocol",
        "model",
        "expected_protocol",
        "expected_family",
        "expected_hosted",
    ),
    (
        (
            "anthropic-messages",
            {"provider_family": "claude"},
            "anthropic-messages",
            "anthropic",
            True,
        ),
        (
            "openai-responses",
            {"catalogProvider": "xai"},
            "openai-responses",
            "xai",
            True,
        ),
        (
            "google-generative-ai",
            {"api_type": "gemini"},
            "google-generative-ai",
            "google",
            True,
        ),
        (
            "openai-completions",
            {"provider_family": "deepseek"},
            "openai-completions",
            "deepseek",
            False,
        ),
    ),
)
def test_dsh_search_route_claims_preserve_run_model_and_hosted_support(
    run_protocol, model, expected_protocol, expected_family, expected_hosted
):
    run = SimpleNamespace(protocol=run_protocol, model_id="managed-model")

    claims = dsh_search_route_claims(run, model)

    assert claims == {
        "search_protocol": expected_protocol,
        "search_model_id": "managed-model",
        "search_family": expected_family,
        "search_uses_run_model": expected_hosted,
    }


def test_provider_family_uses_protocol_only_when_catalog_family_is_absent():
    assert provider_family_for_model({"api_type": "anthropic"}) == "anthropic"
    assert provider_family_for_model({"api_type": "responses"}) == "openai"
    # Presentation labels do not become provider identity.
    assert (
        provider_family_for_model({"name": "China OpenAI", "api_type": "openai"})
        == "openai"
    )
