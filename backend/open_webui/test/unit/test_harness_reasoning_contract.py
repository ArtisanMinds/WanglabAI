from open_webui.utils import agent_runtime, harness_runtime


def test_native_agent_payload_does_not_carry_a_wangh_effort():
    payload = agent_runtime._minimal_agent_payload(
        model_id="deepseek-v4-flash",
        form_data={
            "model": "deepseek-v4-flash",
            "messages": [{"role": "user", "content": "hello"}],
            "params": {"reasoning_effort": "local-legacy"},
        },
        metadata={"user_id": "u", "chat_id": "c", "message_id": "m"},
        api_request=False,
    )
    assert "params" not in payload["form_data"]


def test_public_api_payload_keeps_its_explicit_effort():
    payload = agent_runtime._minimal_agent_payload(
        model_id="deepseek-v4-flash",
        form_data={
            "model": "deepseek-v4-flash",
            "messages": [{"role": "user", "content": "hello"}],
            "params": {"reasoning_effort": "provider-native"},
        },
        metadata={"user_id": "u", "message_id": "m"},
        api_request=True,
    )
    assert payload["form_data"]["params"] == {"reasoning_effort": "provider-native"}


def test_model_page_reasoning_fields_are_not_written_to_dsh_profile():
    route, model = harness_runtime._dsh_profile_overrides(
        {
            "reasoningEfforts": {"off": None, "high": "high"},
            "defaultEffort": "high",
            "thinking_modes": ["instant", "high"],
            "thinkingBudgets": {"high": 4096},
            "description": "keep this model description in WangH",
        }
    )

    assert route == {}
    assert model == {}


def test_deepseek_catalog_route_is_explicit_and_not_name_inferred():
    assert (
        harness_runtime._catalog_provider_for_model({"provider_family": "deepseek"})
        == "deepseek"
    )
    assert (
        harness_runtime._catalog_provider_for_model(
            {"owned_by": "openai", "id": "deepseek-v4-flash"}
        )
        is None
    )
