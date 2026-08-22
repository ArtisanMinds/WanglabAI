from types import SimpleNamespace

import pytest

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


@pytest.mark.asyncio
async def test_native_provider_setup_uses_exact_user_effort_without_catalog_rpc(
    monkeypatch,
):
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, payload, kwargs))
            return {}

    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.request = SimpleNamespace()
    executor.run = SimpleNamespace(
        id="run-a",
        model_id="managed-gpt",
        protocol="openai-responses",
        harness_session_id="session-a",
    )
    executor.user = SimpleNamespace(
        id="user-a",
        settings={"wangh": {"reasoning_efforts": {"managed-gpt": "high"}}},
    )
    executor.model = {
        "id": "managed-gpt",
        "name": "Managed GPT",
        "provider_family": "openai",
    }
    executor.form_data = {}
    executor.metadata = {}
    executor.client = Client()
    executor.connection = {}
    executor.provider = "wanglab-run-test"
    executor.credential_ref = "WANGLAB_MODEL_TEST"
    executor.search_credential_ref = "WANGLAB_SEARCH_TEST"

    async def settings_namespace(_purpose, _namespace_name="llm-pi-ai"):
        return {"revision": 1}

    executor._settings_namespace = settings_namespace
    monkeypatch.setattr(harness_runtime, "harness_search_route", lambda *_args: None)
    monkeypatch.setattr(
        harness_runtime.Users,
        "get_user_by_id",
        lambda _user_id: executor.user,
    )

    await executor._configure_provider("relay-token")

    assert "session.models" not in [method for method, _payload, _kwargs in calls]
    selections = [payload for method, payload, _kwargs in calls if method == "session.selectModel"]
    assert selections == [
        {
            "sessionId": "session-a",
            "provider": "wanglab-run-test",
            "model": "managed-gpt",
            "reasoningEffort": "high",
        }
    ]
