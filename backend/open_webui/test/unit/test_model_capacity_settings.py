import pytest
from pydantic import ValidationError

from open_webui.models.models import ModelForm, ModelMeta
from open_webui.routers.configs import ModelsConfigForm
from open_webui.utils.context_limits import apply_output_limits, get_context_limits
from open_webui.utils.harness_runtime import _model_context_window, _dsh_profile_overrides


def test_model_capacity_and_compaction_threshold_are_independent():
    model = {
        "id": "managed-model",
        "contextWindow": 400_000,
        "maxTokens": 16_000,
        "info": {"meta": {
            "max_context_tokens": 256_000,
            "compaction_threshold_tokens": 128_000,
            "max_output_tokens": 32_000,
            "recommended_output_tokens": 8_000,
        }},
    }
    assert _model_context_window("managed-model", model) == 256_000
    assert _dsh_profile_overrides(model)[1] == {
        "maxTokens": 32_000,
        "defaultMaxTokens": None,
        "compactionThresholdTokens": 128_000,
    }


def test_capacity_only_override_does_not_become_recommended_output():
    assert _dsh_profile_overrides({"meta": {"max_output_tokens": 32_000}})[1] == {
        "maxTokens": 32_000, "defaultMaxTokens": None,
    }


def test_default_context_and_compaction_respect_a_smaller_model_capacity():
    assert get_context_limits("managed") == (256_000, 220_000)
    assert "compactionThresholdTokens" not in _dsh_profile_overrides({})[1]
    model = {"meta": {"max_context_tokens": 128_000, "recommended_context_tokens": 256_000}}
    assert _model_context_window("legacy", model) == 128_000
    assert _dsh_profile_overrides(model)[1]["compactionThresholdTokens"] == 110_000
    assert get_context_limits("legacy", model["meta"]) == (128_000, 110_000)


@pytest.mark.parametrize("model_id", ["gpt-4o-mini", "custom-model"])
def test_unconfigured_capacity_preserves_native_catalog_compaction(model_id):
    from open_webui.routers.dsh_web import _managed_catalog_profile

    model = {"id": model_id, "api_type": "openai", "catalogProvider": "openai"}
    profile = _managed_catalog_profile(model_id, model)["models"][0]
    assert "contextWindow" not in profile
    assert "compactionThresholdTokens" not in profile
    assert "compactionThresholdTokens" not in _dsh_profile_overrides(model)[1]

    model["meta"] = {"max_context_tokens": 128_000}
    profile = _managed_catalog_profile(model_id, model)["models"][0]
    assert profile["contextWindow"] == 128_000
    assert profile["compactionThresholdTokens"] == 110_000

    model["meta"]["compaction_threshold_tokens"] = 90_000
    assert _managed_catalog_profile(model_id, model)["models"][0]["compactionThresholdTokens"] == 90_000


def test_context_lookup_uses_the_saved_compaction_threshold():
    assert get_context_limits("managed", {
        "max_context_tokens": 256_000,
        "compaction_threshold_tokens": 128_000,
        "recommended_context_tokens": 220_000,
    }) == (256_000, 128_000)


def test_output_capacity_preserves_smaller_title_budget_and_ignores_retired_default():
    meta = {"recommended_output_tokens": 8_000, "max_output_tokens": 32_000}
    for body, expected in [({}, 32_000), ({"max_tokens": 128}, 128), ({"max_tokens": 64_000}, 32_000)]:
        apply_output_limits(body, meta)
        assert body["max_tokens"] == expected
    response_body = {"max_output_tokens": 64_000}
    apply_output_limits(response_body, meta)
    assert response_body == {"max_output_tokens": 32_000}


def test_model_form_validates_canonical_pairs_without_rejecting_legacy_hidden_updates():
    form = {"id": "model", "name": "Model", "params": {}, "meta": {}}
    with pytest.raises(ValidationError):
        ModelForm(**{**form, "meta": {
            "max_context_tokens": 128_000, "compaction_threshold_tokens": 128_000,
        }})
    saved = ModelForm(**{**form, "meta": {
        "max_context_tokens": 128_000, "recommended_context_tokens": 256_000, "hidden": True
    }})
    assert saved.meta.hidden is True


def test_retired_output_setting_is_removed_on_read_and_write_without_losing_metadata():
    meta = {
        "max_output_tokens": 4_000,
        "recommended_output_tokens": 8_000,
        "tags": [{"name": "OpenAI"}],
        "hidden": True,
    }
    parsed = ModelMeta.model_validate(meta).model_dump()
    form = ModelForm(id="model", name="Model", meta=meta, params={})

    assert "recommended_output_tokens" not in parsed
    assert "recommended_output_tokens" not in form.model_dump()["meta"]
    assert parsed["max_output_tokens"] == 4_000
    assert parsed["tags"] == [{"name": "OpenAI"}]
    assert parsed["hidden"] is True
    assert meta["recommended_output_tokens"] == 8_000


def test_retired_output_setting_alone_does_not_add_a_provider_budget():
    body = {}
    apply_output_limits(body, {"recommended_output_tokens": 8_000})
    assert body == {}


def test_global_model_defaults_discard_retired_output_setting():
    config = ModelsConfigForm(
        DEFAULT_MODELS=None,
        DEFAULT_PINNED_MODELS=None,
        MODEL_ORDER_LIST=[],
        DEFAULT_MODEL_METADATA={"recommended_output_tokens": 8_000, "capabilities": {"vision": True}},
    )
    assert config.DEFAULT_MODEL_METADATA == {"capabilities": {"vision": True}}
