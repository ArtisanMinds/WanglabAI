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
            {"catalogProvider": "deepseek-official"}
        )
        == "deepseek"
    )
    assert (
        harness_runtime._catalog_provider_for_model(
            {"owned_by": "openai", "id": "deepseek-v4-flash"}
        )
        is None
    )


def test_replay_identity_is_stable_per_session_model_and_native_route():
    values = {
        harness_runtime.harness_replay_identity(
            "agent-session-a",
            "openai-responses",
            "managed-gpt",
            "openai",
            "gpt-5",
            "connection:fingerprint-a:endpoint:https://new-api.example",
        ),
        harness_runtime.harness_replay_identity(
            "agent-session-a",
            "response",
            "managed-gpt",
            "openai",
            "gpt-5",
            "connection:fingerprint-a:endpoint:https://new-api.example",
        ),
    }

    assert len(values) == 1
    identity = values.pop()
    assert identity.startswith("wanglab-replay-v1-")
    assert "agent-session-a" not in identity
    assert "managed-gpt" not in identity


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("session_id", "agent-session-b"),
        ("protocol", "openai-completions"),
        ("model_id", "managed-gpt-mini"),
        ("catalog_provider", "xai"),
        ("catalog_model_id", "gpt-5-mini"),
        (
            "upstream_route_identity",
            "connection:fingerprint-b:endpoint:https://other-new-api.example",
        ),
    ],
)
def test_replay_identity_changes_at_each_native_replay_boundary(field, value):
    route = {
        "session_id": "agent-session-a",
        "protocol": "openai-responses",
        "model_id": "managed-gpt",
        "catalog_provider": "openai",
        "catalog_model_id": "gpt-5",
        "upstream_route_identity": "connection:fingerprint-a:endpoint:https://new-api.example",
    }
    original = harness_runtime.harness_replay_identity(**route)
    changed = harness_runtime.harness_replay_identity(**{**route, field: value})

    assert changed != original


@pytest.mark.parametrize("session_id", ["", "   ", None])
def test_replay_identity_refuses_a_missing_durable_session(session_id):
    with pytest.raises(
        harness_runtime.HarnessRuntimeError,
        match="durable agent session id",
    ):
        harness_runtime.harness_replay_identity(
            session_id,
            "openai-responses",
            "managed-gpt",
            "openai",
            "gpt-5",
            "connection:fingerprint-a:endpoint:https://new-api.example",
        )


def test_upstream_route_identity_resolves_url_index_without_credentials():
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(
                    OPENAI_API_BASE_URLS=[
                        "https://user:secret@new-api.example/v1?token=hidden"
                    ]
                ),
                OPENAI_MODELS={},
            )
        )
    )

    identity = harness_runtime._model_upstream_route_identity(
        request,
        {"id": "managed-gpt", "urlIdx": 0},
        "managed-gpt",
        "gpt-5",
    )

    assert identity == harness_runtime._upstream_connection_identity(
        "https://new-api.example", {}
    )
    assert "secret" not in identity
    assert "token" not in identity


def test_upstream_connection_identity_tracks_endpoint_and_non_secret_mapping():
    first = harness_runtime._upstream_connection_identity(
        "https://new-api.example",
        {"api_type": "responses", "model_ids": ["Managed GPT;gpt-5"]},
    )
    moved = harness_runtime._upstream_connection_identity(
        "https://other-new-api.example",
        {"api_type": "responses", "model_ids": ["Managed GPT;gpt-5"]},
    )
    remapped = harness_runtime._upstream_connection_identity(
        "https://new-api.example",
        {"api_type": "responses", "model_ids": ["Managed GPT;gpt-5-mini"]},
    )

    assert len({first, moved, remapped}) == 3


def test_upstream_route_identity_recovers_a_legacy_alias_from_model_mapping():
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(
                    OPENAI_API_BASE_URLS=["https://unused.example/v1", "https://claude.example/v1"],
                    OPENAI_API_CONFIGS={
                        "1": {
                            "enable": True,
                            "api_type": "anthropic",
                            "model_ids": ["Claude Sonnet;claude-sonnet-4-6"],
                        }
                    },
                ),
                OPENAI_MODELS={},
            )
        )
    )

    identity = harness_runtime._model_upstream_route_identity(
        request,
        {"id": "Claude Sonnet"},
        "Claude Sonnet",
        "claude-sonnet-4-6",
    )

    assert identity == harness_runtime._upstream_connection_identity(
        "https://claude.example",
        request.app.state.config.OPENAI_API_CONFIGS["1"],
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
    executor.request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(
                    OPENAI_API_BASE_URLS=["https://new-api.example/v1"]
                ),
                OPENAI_MODELS={},
            )
        )
    )
    executor.run = SimpleNamespace(
        id="run-a",
        session_id="agent-session-a",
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
        "urlIdx": 0,
    }
    executor.form_data = {}
    executor.metadata = {}
    executor.client = Client()
    executor.connection = {}
    executor.provider = "wanglab-run-test"
    executor.credential_ref = "WANGLAB_MODEL_TEST"

    async def settings_namespace(_purpose, _namespace_name="llm-pi-ai"):
        return {"revision": 1}

    executor._settings_namespace = settings_namespace
    monkeypatch.setattr(
        harness_runtime.Users,
        "get_user_by_id",
        lambda _user_id: executor.user,
    )

    await executor._configure_provider("relay-token")

    assert "session.models" not in [method for method, _payload, _kwargs in calls]
    writes = [
        payload for method, payload, _kwargs in calls if method == "settings.mutate"
    ]
    profile = writes[0]["ops"][0]["value"]
    assert writes[0]["ops"][0]["path"] == ["providers", "wanglab-run-test"]
    assert profile["replayIdentity"] == harness_runtime.harness_replay_identity(
        "agent-session-a",
        "openai-responses",
        "managed-gpt",
        "openai",
        "managed-gpt",
        harness_runtime._upstream_connection_identity("https://new-api.example", {}),
    )
    selections = [
        payload for method, payload, _kwargs in calls if method == "session.selectModel"
    ]
    assert selections == [
        {
            "sessionId": "session-a",
            "provider": "wanglab-run-test",
            "model": "managed-gpt",
            "reasoningEffort": "high",
        }
    ]
