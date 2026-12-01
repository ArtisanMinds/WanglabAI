import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from open_webui.routers import agents, dsh_web, gemini
from open_webui.utils import harness_runtime, model_reasoning


def test_doubao_seed_21_reasoning_uses_ark_efforts_and_thinking_switch(monkeypatch):
    monkeypatch.setattr(model_reasoning, "MODEL_REASONING_OVERRIDES", {})
    model = {
        "id": "doubao-seed-2.1-pro",
        "catalogProvider": "doubao",
        "catalogModelId": "doubao-seed-2.1-pro",
        "api_type": "openai",
    }
    expected = {"off": None, "low": "low", "medium": "medium", "high": "high"}
    assert model_reasoning.model_reasoning_efforts("doubao", model["id"]) == expected
    dispatched = harness_runtime._dsh_profile_overrides(model)[1]
    assert dispatched["reasoningEfforts"] == expected
    assert dispatched["compat"] == {
        "supportsReasoningEffort": True,
        "thinkingFormat": "deepseek",
    }


@pytest.mark.parametrize("native_id", ["doubao-seed-2.1-lite", "doubao-seed-2-1-lite-260915"])
def test_doubao_seed_21_lite_shares_all_seven_efforts_between_directory_and_dispatch(monkeypatch, native_id):
    monkeypatch.setattr(model_reasoning, "MODEL_REASONING_OVERRIDES", {})
    model = {"id": "doubao-seed-2.1-lite", "catalogProvider": "doubao",
             "catalogModelId": native_id, "api_type": "openai"}
    directory = dsh_web._managed_catalog_profile(model["id"], model)["models"][0]
    dispatched = harness_runtime._dsh_profile_overrides(model)[1]
    assert directory["reasoningEfforts"] == dispatched["reasoningEfforts"] == {
        "off": None, "minimal": "minimal", "low": "low", "medium": "medium",
        "high": "high", "xhigh": "xhigh", "max": "max",
    }
    assert directory["compat"] == dispatched["compat"] == {
        "supportsReasoningEffort": True, "thinkingFormat": "deepseek",
    }


@pytest.mark.parametrize("provider,native_id", [
    ("moonshotai", "kimi-k3"), ("moonshotai", "kimi-k3.1-pro"),
    (None, "kimi-k3.1-pro"), ("zai", "glm-5.3"), ("zai", "glm-5.3-flash"),
    ("zai", "glm-5.4"),
])
def test_chat_reasoning_levels_match_directory_and_dispatch(monkeypatch, provider, native_id):
    compose = json.loads((Path(__file__).resolve().parents[4] / "wangh/deploy/production/compose.json").read_text())
    monkeypatch.setattr(model_reasoning, "MODEL_REASONING_OVERRIDES", json.loads(
        compose["services"]["webui"]["environment"]["WANGLAB_MODEL_REASONING_OVERRIDES"]
    ))
    model = {"id": native_id, "api_type": "openai", "catalogModelId": native_id}
    if provider:
        model["catalogProvider"] = provider
    directory = dsh_web._managed_catalog_profile(native_id, model)["models"][0]
    dispatched = harness_runtime._dsh_profile_overrides(model)[1]
    assert directory["reasoningEfforts"] == dispatched["reasoningEfforts"] == {
        "low": "low", "high": "high", "max": "max",
    }
    assert directory["compat"]["supportsReasoningEffort"] is True


def test_production_channel_efforts_are_shared_by_directory_and_dispatch(monkeypatch):
    compose = json.loads((Path(__file__).resolve().parents[4] / "wangh/deploy/production/compose.json").read_text())
    configured = json.loads(compose["services"]["webui"]["environment"]["WANGLAB_MODEL_REASONING_OVERRIDES"])
    monkeypatch.setattr(model_reasoning, "MODEL_REASONING_OVERRIDES", configured)
    model = {"id": "Gemini Hydrogen", "catalogProvider": "google", "catalogModelId": "gemini-4-hydrogen", "api_type": "gemini"}
    directory = dsh_web._managed_catalog_profile(model["id"], model)["models"][0]
    dispatched = harness_runtime._dsh_profile_overrides(model)[1]
    assert directory["requestModelId"] == "gemini-4-hydrogen"
    assert directory["reasoningEfforts"] == dispatched["reasoningEfforts"] == {
        "low": "LOW", "medium": "MEDIUM", "high": "HIGH",
    }
    assert gemini._gemini_thinking_config("gemini-4-hydrogen", "instant") == {"thinkingLevel": "LOW"}
    with pytest.raises(HTTPException) as error:
        gemini._gemini_thinking_config("gemini-4-hydrogen", "minimal")
    assert error.value.status_code == 400
    assert "reasoningEfforts" not in harness_runtime._dsh_profile_overrides({
        "id": "gpt-6-astra", "catalogProvider": "openai",
    })[1]


def test_grok_47_uses_one_reasoning_policy_for_selection_dispatch_and_search(monkeypatch):
    compose = json.loads((Path(__file__).resolve().parents[4] / "wangh/deploy/production/compose.json").read_text())
    configured = json.loads(compose["services"]["webui"]["environment"]["WANGLAB_MODEL_REASONING_OVERRIDES"])
    monkeypatch.setattr(model_reasoning, "MODEL_REASONING_OVERRIDES", configured)
    model = {
        "id": "grok-4.7", "api_type": "responses", "catalogProvider": "xai",
        "catalogModelId": "grok-4.7",
        "info": {"meta": {
            "max_context_tokens": 256000,
            "compaction_threshold_tokens": 220000,
            "dsh": {"reasoning": "high", "compat": {"supportsLongCacheRetention": False}},
            "capabilities": {"text": True, "vision": True},
        }},
    }
    directory = dsh_web._managed_catalog_profile(model["id"], model)
    route, dispatched = harness_runtime._dsh_profile_overrides(model)
    assert directory["catalogProvider"] == "xai"
    assert directory["reasoning"] == route["reasoning"] == "high"
    entry = directory["models"][0]
    assert entry["requestModelId"] == "grok-4.7"
    assert entry["contextWindow"] == 256000
    assert entry["compactionThresholdTokens"] == 220000
    assert entry["input"] == ["text", "image"]
    assert entry["reasoningEfforts"] == dispatched["reasoningEfforts"] == {
        "low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh",
    }
    assert entry["compat"] == {"supportsLongCacheRetention": False}
    assert harness_runtime.harness_search_route_claims(
        SimpleNamespace(model_id=model["id"], protocol="openai-responses"), model
    ) == {
        "search_protocol": "openai-responses", "search_model_id": "grok-4.7",
        "search_family": "xai", "search_uses_run_model": True,
    }


@pytest.mark.parametrize("native_id", ["gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon"])
def test_gemini_4_native_route_shares_the_channel_efforts_with_dispatch(monkeypatch, native_id):
    compose = json.loads((Path(__file__).resolve().parents[4] / "wangh/deploy/production/compose.json").read_text())
    configured = json.loads(compose["services"]["webui"]["environment"]["WANGLAB_MODEL_REASONING_OVERRIDES"])
    monkeypatch.setattr(model_reasoning, "MODEL_REASONING_OVERRIDES", configured)
    model = {
        "id": native_id, "api_type": "gemini", "catalogProvider": "google",
        "catalogModelId": native_id,
        "info": {"meta": {"capabilities": {"text": True, "vision": True}}},
    }
    directory = dsh_web._managed_catalog_profile(model["id"], model)
    dispatched = harness_runtime._dsh_profile_overrides(model)[1]
    assert directory["api"] == "google-generative-ai"
    assert directory["baseURL"].endswith("/relay/v1beta")
    assert directory["models"][0]["requestModelId"] == native_id
    expected = {
        "low": "LOW", "medium": "MEDIUM", "high": "HIGH",
    }
    if native_id == "gemini-4-neon":
        expected["xhigh"] = "XHIGH"
    assert directory["models"][0]["reasoningEfforts"] == dispatched["reasoningEfforts"] == expected
    assert directory["models"][0]["input"] == ["text", "image"]
    assert "compat" not in directory["models"][0]
    assert "compat" not in dispatched
    from open_webui.utils.library.model_gateway import text_reasoning_levels

    assert text_reasoning_levels(model, native_id) == tuple(expected)
    for effort, level in expected.items():
        assert gemini._gemini_thinking_config(model["id"], effort) == {
            "includeThoughts": True, "thinkingLevel": level,
        }
    for effort in set(model_reasoning.REASONING_LEVELS) - expected.keys():
        with pytest.raises(HTTPException) as error:
            gemini._gemini_thinking_config(model["id"], effort)
        assert error.value.status_code == 400


@pytest.mark.parametrize("reasoning", [True, False, None])
def test_discovery_reasoning_flags_are_not_profile_defaults(reasoning):
    assert "reasoning" not in harness_runtime._dsh_profile_overrides({
        "id": "custom", "reasoning": reasoning,
    })[0]


def test_fable_native_adaptive_efforts_are_shared_by_directory_and_dispatch(monkeypatch):
    efforts = {level: level for level in ("low", "medium", "high", "xhigh", "max")}
    monkeypatch.setattr(model_reasoning, "MODEL_REASONING_OVERRIDES", {
        "anthropic/claude-fable-5-2": efforts,
    })
    model = {
        "id": "claude-fable-5-2", "api_type": "anthropic",
        "catalogProvider": "anthropic", "catalogModelId": "claude-fable-5-2",
        "info": {"meta": {
            "max_context_tokens": 256000,
            "compaction_threshold_tokens": 220000,
            "capabilities": {"text": True, "vision": True},
            "dsh": {
                "compat": {"forceAdaptiveThinking": True},
            },
        }},
    }
    directory = dsh_web._managed_catalog_profile(model["id"], model)
    dispatched = harness_runtime._dsh_profile_overrides(model)[1]
    assert directory["api"] == "anthropic-messages"
    entry = directory["models"][0]
    assert entry["requestModelId"] == entry["catalogModelId"] == "claude-fable-5-2"
    assert entry["reasoningEfforts"] == dispatched["reasoningEfforts"] == efforts
    assert entry["compat"] == dispatched["compat"] == {"forceAdaptiveThinking": True}
    assert entry["input"] == ["text", "image"]
    assert entry["contextWindow"] == 256000
    assert entry["compactionThresholdTokens"] == 220000


@pytest.mark.parametrize("model,effort,field,value", [
    ("gemini-3.8-flash", "medium", "thinkingLevel", "MEDIUM"),
    ("gemini-3-pro-preview", "medium", "thinkingLevel", "HIGH"),
    ("gemini-3.0-pro", "medium", "thinkingLevel", "HIGH"),
    ("gemini-3-flash-preview", "minimal", "thinkingLevel", "MINIMAL"),
    ("gemini-4-argon", "medium", "thinkingLevel", "MEDIUM"),
    ("gemini-4-carbon", "medium", "thinkingLevel", "MEDIUM"),
    ("gemini-4-hydrogen", "medium", "thinkingLevel", "MEDIUM"),
    ("gemini-4-neon", "xhigh", "thinkingLevel", "XHIGH"),
    ("gemini-2.5-pro", "high", "thinkingBudget", 32768),
    ("gemini-2.5-flash-lite", "minimal", "thinkingBudget", 512),
])
def test_google_compatibility_mapping_matches_pi_model_families(model, effort, field, value):
    assert gemini._gemini_thinking_config(model, effort) == {"includeThoughts": True, field: value}


def test_google_channel_override_takes_precedence_over_default_mapping(monkeypatch):
    monkeypatch.setattr(model_reasoning, "MODEL_REASONING_OVERRIDES", {
        "google/gemini-4-argon": {"medium": "LOW"},
    })
    assert gemini._gemini_thinking_config("gemini-4-argon", "medium") == {
        "includeThoughts": True, "thinkingLevel": "LOW",
    }


@pytest.mark.parametrize("requested,allowed", [("Managed Gemini", True), ("gemini-4-argon", True), ("other-model", False), ({}, False)])
def test_relay_accepts_only_the_bound_model_and_its_authorized_native_id(monkeypatch, requested, allowed):
    run = SimpleNamespace(id="run", model_id="Managed Gemini", protocol="google-generative-ai", status="running")
    model = {"id": run.model_id, "catalogModelId": "gemini-4-argon"}
    monkeypatch.setattr(agents, "_relay_claims", lambda _: {"agent_run_id": run.id})
    monkeypatch.setattr(agents.Agents, "get_run", lambda *_args, **_kwargs: run)
    monkeypatch.setattr(agents, "relay_run_eligible", lambda _: True)
    monkeypatch.setattr(agents, "ensure_sufficient_credit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(agents, "_normalize_relay_run_protocol", lambda actual: actual)
    monkeypatch.setattr(agents, "load_agent_run_payload", lambda _: {"metadata": {}})
    monkeypatch.setattr(agents, "_resolve_authorized_relay_model", AsyncMock(return_value=(run.model_id, model)))
    monkeypatch.setattr(agents.Models, "get_model_by_id", lambda _: model)
    access = []
    monkeypatch.setattr(agents, "check_model_access", lambda *_args, **_kwargs: access.append(True))
    monkeypatch.setattr(agents, "_relay_metadata", lambda *_args: {})
    monkeypatch.setattr(agents, "BYPASS_MODEL_ACCESS_CONTROL", False)
    operation = agents._relay_run_and_model(
        SimpleNamespace(state=SimpleNamespace()), SimpleNamespace(id="member", role="user"),
        requested_model=requested, run_header=run.id,
    )
    if allowed:
        assert asyncio.run(operation) == (run, model, False)
        assert access == [True]
    else:
        with pytest.raises(HTTPException) as error:
            asyncio.run(operation)
        assert error.value.status_code == 400
