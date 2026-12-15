import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from open_webui.utils import agent_runtime, harness_runtime


@pytest.mark.parametrize(
    "workspace_root", [None, "/home/user/workspace/.projects/7/src"]
)
@pytest.mark.parametrize("edit_before_seq", [None, 0, 9])
@pytest.mark.parametrize("execution_workspace_root", [None, "/home/user/workspace/.folders/shared"])
def test_native_draft_and_edit_preserve_the_existing_session_owner(
    monkeypatch, workspace_root, edit_before_seq, execution_workspace_root
):
    calls = []
    run_calls = []
    workspace = SimpleNamespace(
        id="workspace-a",
        terminal_id=None,
        policy_id="default",
    )
    session = SimpleNamespace(
        id="session-a",
        project_id=7 if workspace_root else None,
        context_state={"workspace_root": workspace_root} if workspace_root else {},
    )
    run = SimpleNamespace(id="run-a")

    monkeypatch.setattr(
        agent_runtime, "protocol_for_model", lambda _model: "openai-responses"
    )
    monkeypatch.setattr(
        agent_runtime,
        "select_harness_worker",
        lambda *_args, **_kwargs: "http://worker",
    )
    monkeypatch.setattr(
        agent_runtime.Agents, "get_or_create_workspace", lambda **_kwargs: workspace
    )

    def get_or_create_session(**kwargs):
        calls.append(kwargs)
        return session

    monkeypatch.setattr(
        agent_runtime.Agents, "get_or_create_session", get_or_create_session
    )

    def create_run(**kwargs):
        run_calls.append(kwargs)
        return run, False

    monkeypatch.setattr(agent_runtime.Agents, "create_run", create_run)
    payloads = []

    def encrypt(payload):
        payloads.append(payload)
        return "encrypted"

    monkeypatch.setattr(agent_runtime, "encrypt_json", encrypt)

    result, created = agent_runtime.prepare_agent_run(
        user_id="user-a",
        chat_id="draft-" + "a" * 32,
        message_id="message-a",
        model_id="model-a",
        model={"id": "model-a"},
        form_data={"model": "model-a", "messages": []},
        metadata={
            "dsh_native": True,
            "dsh_unmaterialized_draft": edit_before_seq is None,
            "harness_session_id": "draft-" + "a" * 32,
            **({"dsh_edit_before_seq": edit_before_seq} if edit_before_seq is not None else {}),
        },
        workspace_root=workspace_root,
        execution_workspace_root=execution_workspace_root,
    )

    assert result is run
    assert created is False
    assert calls[0]["chat_id"] == (None if edit_before_seq is None else "draft-" + "a" * 32)
    assert calls[0]["harness_session_id"] == "draft-" + "a" * 32
    assert calls[0]["workspace_root"] == workspace_root
    assert run_calls[0]["config"]["cwd"] == (
        execution_workspace_root or workspace_root
        or (
            "/home/user/workspace/.wangh/chats/"
            f"{agent_runtime.workspace_key('user-a:draft-' + 'a' * 32)}"
        )
    )
    if execution_workspace_root:
        assert run_calls[0]["config"]["native_cwd"] == (
            workspace_root or "/home/user/workspace/.wangh/chats/"
            + agent_runtime.workspace_key('user-a:draft-' + 'a' * 32)
        )
    if edit_before_seq is not None:
        assert run_calls[0]["config"]["harness_session"] == {
            "mode": "fork", "source_session_id": "draft-" + "a" * 32,
            "before_seq": edit_before_seq,
        }
        assert payloads[0]["metadata"]["dsh_edit_before_seq"] == edit_before_seq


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


def test_native_agent_payload_preserves_edit_capability_snapshot():
    capabilities = {"enabledTools": {"tools": []}, "enabledSkills": {"skills": ["review"]}}
    payload = agent_runtime._minimal_agent_payload(
        model_id="deepseek-v4-flash",
        form_data={"model": "deepseek-v4-flash", "messages": []},
        metadata={"dsh_edit_before_seq": 3, "dsh_edit_capabilities": capabilities},
        api_request=False,
    )
    assert payload["metadata"]["dsh_edit_capabilities"] == capabilities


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


@pytest.mark.parametrize("model, protocol", [
    ({"id": "claude-opus-5-5", "api_type": "anthropic"}, None),
    ({"id": "saved-alias"}, "anthropic-messages"),
])
def test_anthropic_messages_relay_declares_its_wire_capabilities(model, protocol):
    route, _ = harness_runtime._dsh_profile_overrides(model, protocol=protocol)
    assert route["compat"] == {
        "supportsMidConvoSystemMessages": False,
        "supportsMidConvoToolChanges": False,
        "supportsMidConvoEffort": False,
    }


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


@pytest.mark.parametrize(
    "family,provider", [("kimi", "moonshotai"), ("moonshotai", "moonshotai"), ("glm", "zai"), ("zai", "zai")]
)
def test_completions_families_select_their_own_reasoning_catalog(family, provider):
    assert harness_runtime._catalog_provider_for_model(
        {"provider_family": family, "owned_by": "openai"}
    ) == provider


@pytest.mark.parametrize(
    "protocol,family,expected_family,search_protocol",
    [
        ("responses", "openai-codex", "openai", "openai-responses"),
        ("anthropic", "anthropic", "anthropic", "anthropic-messages"),
        ("gemini", "google", "google", "google-generative-ai"),
        ("chat", "deepseek", "deepseek", "anthropic-messages"),
        ("chat", "moonshotai", "moonshotai", "openai-completions"),
    ],
)
def test_native_search_uses_the_run_model_and_provider_search_protocol(protocol, family, expected_family, search_protocol):
    run = SimpleNamespace(model_id="Managed Alias", protocol=protocol)
    claims = harness_runtime.harness_search_route_claims(run, {"catalogProvider": family})
    assert claims == {
        "search_protocol": search_protocol,
        "search_model_id": "Managed Alias",
        "search_family": expected_family,
        "search_uses_run_model": True,
    }


def test_search_credential_ref_is_stable_and_distinct_from_model_ref():
    first = harness_runtime.harness_search_credential_ref("run-a")
    second = harness_runtime.harness_search_credential_ref("run-a")

    assert first == second
    assert first.startswith("WANGLAB_SEARCH_")
    assert first != harness_runtime.harness_credential_ref(
        "run-a", "managed-gpt", "openai-responses"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict_code", [None, "settings-conflict", "settings/conflict"])
async def test_relay_cleanup_unsets_model_and_search_credentials(monkeypatch, conflict_code):
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, payload, kwargs))
            if method == "settings.mutate" and conflict_code and sum(
                name == method for name, _payload, _kwargs in calls
            ) == 1:
                raise harness_runtime.HarnessRpcError(method, {"code": conflict_code})
            return (
                {"namespaces": [{"ns": "llm-pi-ai"}]}
                if method == "settings.describe"
                else {}
            )

    run = SimpleNamespace(
        id="run-a",
        model_id="managed-gpt",
        protocol="openai-responses",
    )
    await harness_runtime._unset_harness_run_relay_resources(
        Client(), rpc_scope="test", run=run
    )

    unset_refs = {
        payload["ref"]
        for method, payload, _kwargs in calls
        if method == "credentials.unset"
    }
    assert unset_refs == {
        harness_runtime.harness_credential_ref(
            "run-a", "managed-gpt", "openai-responses"
        ),
        harness_runtime.harness_search_credential_ref("run-a"),
        harness_runtime.harness_search_credential_ref("run-a-flash"),
    }
    assert sum(method == "settings.mutate" for method, _, _ in calls) == (2 if conflict_code else 1)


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
                    OPENAI_API_BASE_URLS=[
                        "https://unused.example/v1",
                        "https://claude.example/v1",
                    ],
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


def _provider_setup_executor(client):
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.request = SimpleNamespace(
        state=SimpleNamespace(_wangh_authorized_model_catalogs={("user-a", False): {}}),
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(
                    OPENAI_API_BASE_URLS=["https://new-api.example/v1"],
                    OPENAI_API_CONFIGS={},
                ),
                OPENAI_MODELS={},
                MODELS={},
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
    executor.client = client
    executor.connection = {}
    executor.provider = "wanglab-run-test"
    executor.credential_ref = "WANGLAB_MODEL_TEST"

    async def settings_namespace(_purpose, _namespace_name="llm-pi-ai"):
        return {"revision": 1}

    executor._settings_namespace = settings_namespace
    return executor


@pytest.mark.asyncio
@pytest.mark.parametrize('capabilities', [
    {},
    {'web_fetch': False},
    {'web_fetch': True, 'web_search': False},
    {'web_fetch': False, 'web_search': True},
])
async def test_bind_model_ignores_legacy_model_web_tool_flags(monkeypatch, capabilities):
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, payload))
            return {}

    executor = _provider_setup_executor(Client())
    executor.model['info'] = {'meta': {'capabilities': capabilities}}
    monkeypatch.setattr(harness_runtime.Users, 'get_user_by_id', lambda _id: executor.user)
    await executor._configure_provider('relay-token')
    binding = next(payload for method, payload in calls if method == 'session.bindModel')
    assert binding['webToolDefaults'] == {'fetch': True}


@pytest.mark.asyncio
@pytest.mark.parametrize("model_id,effort", [("managed-gpt", "low"), ("other-model", "medium"), ("managed-gpt", None)])
async def test_edit_replaces_the_fork_choice_with_the_submitted_model_and_effort(monkeypatch, model_id, effort):
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, payload))
            return {}

    executor = _provider_setup_executor(Client())
    executor.run.model_id = model_id
    executor.metadata = {"dsh_edit_before_seq": 147, "dsh_edit_model_selection": {
        "provider": "managed-route", "model": model_id,
        **({"reasoningEffort": effort} if effort is not None else {}),
    }}
    monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", lambda _id: executor.user)
    await executor._configure_provider("relay-token")
    expected = {"provider": executor.provider, "model": model_id,
        **({"reasoningEffort": effort} if effort is not None else {})}
    bound = next(payload for method, payload in calls if method == "session.bindModel")
    assert bound["selection"] == expected
    assert calls[-1] == ("session.selectModel", {"sessionId": "session-a", **expected})
    assert "session.models" not in [method for method, _payload in calls]


@pytest.mark.asyncio
async def test_edit_does_not_silently_replace_a_rejected_explicit_effort(monkeypatch):
    class Client:
        async def rpc(self, method, payload, **kwargs):
            if method == "session.bindModel":
                raise harness_runtime.HarnessRpcError(method, {
                    "code": "session/model-unavailable", "message": "Unsupported effort", "details": {},
                })
            assert method != "session.selectModel"
            return {}

    executor = _provider_setup_executor(Client())
    executor.metadata = {"dsh_edit_before_seq": 147, "dsh_edit_model_selection": {
        "provider": "managed-route", "model": executor.run.model_id, "reasoningEffort": "low",
    }}
    monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", lambda _id: executor.user)
    clear = Mock()
    monkeypatch.setattr(harness_runtime, "_clear_user_reasoning_effort", clear)
    with pytest.raises(harness_runtime.HarnessRpcError, match="Unsupported effort"):
        await executor._configure_provider("relay-token")
    clear.assert_not_called()


@pytest.mark.asyncio
async def test_edit_restores_submit_time_tool_and_skill_choices_after_fork():
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, payload, kwargs))
            if method == "tool.select":
                return {"tools": payload["tools"]}
            if method == "skill.select":
                return {"skills": payload["skills"]}
            raise AssertionError(f"Unexpected RPC: {method}")

    executor = _provider_setup_executor(Client())
    executor.metadata = {
        "dsh_edit_before_seq": 147,
        "dsh_edit_capabilities": {
            "enabledTools": {"tools": ["read", "web_search"], "subagentsEnabled": False},
            "enabledSkills": {"skills": []},
        },
    }
    restored = await executor._restore_edit_capabilities()
    assert restored == ["read", "web_search"]
    assert [(method, payload) for method, payload, _ in calls] == [
        ("tool.select", {"sessionId": "session-a", "tools": ["read", "web_search"], "subagentsEnabled": False}),
        ("skill.select", {"sessionId": "session-a", "skills": []}),
    ]


@pytest.mark.asyncio
async def test_edit_capability_restore_rejects_non_edit_runs():
    executor = _provider_setup_executor(SimpleNamespace())
    executor.metadata = {"dsh_edit_capabilities": {"enabledTools": {"tools": []}}}
    with pytest.raises(harness_runtime.HarnessRuntimeError, match="require message editing"):
        await executor._restore_edit_capabilities()


@pytest.mark.asyncio
async def test_native_provider_setup_uses_exact_user_effort_without_catalog_rpc(
    monkeypatch,
):
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, payload, kwargs))
            return {}

    executor = _provider_setup_executor(Client())
    monkeypatch.setattr(
        harness_runtime.Users,
        "get_user_by_id",
        lambda _user_id: executor.user,
    )

    await executor._configure_provider("relay-token")

    assert "session.models" not in [method for method, _payload, _kwargs in calls]
    credential_writes = [
        payload for method, payload, _kwargs in calls if method == "credentials.set"
    ]
    assert {item["ref"] for item in credential_writes} == {
        "WANGLAB_MODEL_TEST",
        harness_runtime.harness_search_credential_ref("run-a"),
    }
    assert {item["value"] for item in credential_writes} == {"relay-token"}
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
        payload for method, payload, _kwargs in calls if method == "session.bindModel"
    ]
    assert selections == [
        {
            "sessionId": "session-a",
            "owner": "run-a",
            "selection": {
                "provider": "wanglab-run-test",
                "model": "managed-gpt",
                "reasoningEffort": "high",
            },
            "webToolDefaults": {"fetch": True},
            "subagentModels": [],
        }
    ]


@pytest.mark.asyncio
async def test_image_provider_binding_suppresses_tools_and_runtime_context(monkeypatch):
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, payload))
            return {}

    executor = _provider_setup_executor(Client())
    executor.model["is_image_model"] = True
    executor.model["info"] = {"meta": {"capabilities": {"web_fetch": True, "web_search": True}}}
    executor.run.protocol = "openai-completions"
    monkeypatch.setattr(
        harness_runtime.Users, "get_user_by_id", lambda _user_id: executor.user
    )

    await executor._configure_provider("relay-token")

    binding = next(payload for method, payload in calls if method == "session.bindModel")
    assert binding == {
        "sessionId": "session-a",
        "owner": "run-a",
        "selection": {"provider": "wanglab-run-test", "model": "managed-gpt"},
        "subagentModels": [],
        "tools": [],
        "includeRuntimeContext": False,
    }
    profile = next(payload for method, payload in calls if method == "settings.mutate")["ops"][0]["value"]
    assert profile["imageGeneration"] is True
    assert profile["models"][0]["reasoningEfforts"] is False
    from open_webui.utils.image_generation import IMAGE_RELAY_TIMEOUT_MS

    assert profile["streamIdleTimeoutMs"] == IMAGE_RELAY_TIMEOUT_MS
    assert profile["timeoutMs"] == IMAGE_RELAY_TIMEOUT_MS
    assert profile["retryPolicy"] == {"mode": "normal", "maxRetries": 0}


def test_image_catalog_and_dispatch_share_deadline_and_do_not_retry_by_default():
    from open_webui.routers import dsh_web
    from open_webui.utils.image_generation import IMAGE_GENERATION_TIMEOUT_SECONDS, IMAGE_RELAY_TIMEOUT_MS

    model = {"id": "gpt-image-2.5-flare", "is_image_model": True, "api_type": "openai"}
    route, _ = harness_runtime._dsh_profile_overrides(model)
    catalog = dsh_web._managed_catalog_profile(model["id"], model)
    assert IMAGE_RELAY_TIMEOUT_MS > IMAGE_GENERATION_TIMEOUT_SECONDS * 1000
    for field in ("streamIdleTimeoutMs", "timeoutMs", "retryPolicy"):
        assert catalog[field] == route[field]
    assert route["retryPolicy"]["maxRetries"] == 0


@pytest.mark.parametrize("api_type,protocol", [
    ("responses", "openai-responses"),
    ("anthropic", "anthropic-messages"),
])
def test_gateway_timeout_does_not_resubmit_the_same_generation(api_type, protocol):
    from open_webui.routers import dsh_web

    model = {"id": "saved-alias", "api_type": api_type}
    catalog = dsh_web._managed_catalog_profile(model["id"], model)
    route, _ = harness_runtime._dsh_profile_overrides({"id": model["id"]}, protocol=protocol)
    assert route["retryPolicy"] == catalog["retryPolicy"]
    assert route["retryPolicy"]["mode"] == "normal"
    assert set(route["retryPolicy"]["retryableCodes"]) == {
        "EMPTY_RESPONSE", "INVALID_TOOL_ARGUMENTS", "RATE_LIMIT", "SERVER", "TRANSPORT",
    }
    assert "streamIdleTimeoutMs" not in route
    assert "timeoutMs" not in route

    policy = {"mode": "normal", "maxRetries": 1, "retryableCodes": ["TIMEOUT"]}
    route, _ = harness_runtime._dsh_profile_overrides(model, {"retry_policy": policy})
    assert route["retryPolicy"] == policy


def test_text_deadline_is_unchanged_and_explicit_image_controls_are_preserved():
    route, _ = harness_runtime._dsh_profile_overrides({"id": "gpt-6-sol"})
    assert "streamIdleTimeoutMs" not in route
    assert "timeoutMs" not in route
    assert "retryPolicy" not in route
    policy = {"mode": "normal", "maxRetries": 1, "retryableCodes": ["RATE_LIMIT"]}
    model = {"id": "gpt-image-2.5-flare", "is_image_model": True,
             "info": {"meta": {"dsh": {"streamIdleTimeoutMs": 1_200_000,
                                       "timeoutMs": 1_200_000, "retryPolicy": policy}}}}
    route, _ = harness_runtime._dsh_profile_overrides(model)
    assert route["streamIdleTimeoutMs"] == route["timeoutMs"] == 1_200_000
    assert route["retryPolicy"] == policy


@pytest.mark.asyncio
@pytest.mark.parametrize("unavailable_code", ["model-unavailable", "session/model-unavailable"])
async def test_native_provider_setup_drops_a_stale_exact_model_effort(monkeypatch, unavailable_code):
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, copy.deepcopy(payload), kwargs))
            if method == "session.bindModel" and "reasoningEffort" in payload["selection"]:
                raise harness_runtime.HarnessRpcError(
                    method,
                    {
                        "code": unavailable_code,
                        "message": 'model does not support reasoning effort "high"',
                    },
                )
            return {}

    executor = _provider_setup_executor(Client())
    cleared = []
    monkeypatch.setattr(
        harness_runtime.Users,
        "get_user_by_id",
        lambda _user_id: executor.user,
    )
    monkeypatch.setattr(
        harness_runtime,
        "_clear_user_reasoning_effort",
        lambda user, model_id: cleared.append((user.id, model_id)),
    )

    await executor._configure_provider("relay-token")

    selections = [
        payload for method, payload, _kwargs in calls if method == "session.bindModel"
    ]
    assert selections == [
        {
            "sessionId": "session-a",
            "owner": "run-a",
            "selection": {
                "provider": "wanglab-run-test",
                "model": "managed-gpt",
                "reasoningEffort": "high",
            },
            "webToolDefaults": {"fetch": True},
            "subagentModels": [],
        },
        {
            "sessionId": "session-a",
            "owner": "run-a",
            "selection": {"provider": "wanglab-run-test", "model": "managed-gpt"},
            "webToolDefaults": {"fetch": True},
            "subagentModels": [],
        },
    ]
    assert cleared == [("user-a", "managed-gpt")]


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict_code", ["settings-conflict", "settings/conflict"])
async def test_native_provider_setup_reloads_revision_after_concurrent_settings_write(monkeypatch, conflict_code):
    revisions = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            if method == "settings.mutate":
                revisions.append(payload["expectedRevision"])
                if len(revisions) == 1:
                    raise harness_runtime.HarnessRpcError(method, {"code": conflict_code})
            return {}

    executor = _provider_setup_executor(Client())
    monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", lambda _user_id: executor.user)

    async def namespace(_purpose):
        return {"revision": len(revisions) + 1}

    executor._settings_namespace = namespace
    await executor._configure_provider("relay-token")
    assert revisions == [1, 2]


@pytest.mark.asyncio
async def test_native_session_recovery_selects_the_committed_work_mode(monkeypatch):
    calls = []

    class Client:
        async def rpc(self, method, payload, **kwargs):
            calls.append((method, payload))
            if method == "session.projections":
                return {"kind": "sequenced", "values": {"agentPreset": "minimal"}}
            assert method == "agentPreset.select"
            return "standard"

    executor = _provider_setup_executor(Client())
    executor.run.config = {"agent_preset": "standard", "cwd": "/workspace"}
    monkeypatch.setattr(harness_runtime.Agents, "set_session_agent_preset", lambda *_args, **_kwargs: object())
    await executor._create_or_select_harness_session()
    assert calls == [
        ("session.projections", {"sessionId": "session-a"}),
        ("agentPreset.select", {"sessionId": "session-a", "agentPreset": "standard"}),
    ]
    assert executor._session_ready_preset == "standard"


@pytest.mark.asyncio
async def test_native_execution_does_not_schedule_openwebui_title(monkeypatch):
    executor_options = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, _error_type, _error, _traceback):
            return False

    class Executor:
        def __init__(self, **kwargs):
            executor_options.append(kwargs)

        async def execute(self, _relay_token):
            raise harness_runtime.HarnessRuntimeError("provider unavailable")

    async def worker_for_run(_run):
        return "http://dsh-worker"

    request = SimpleNamespace(
        state=SimpleNamespace(token=SimpleNamespace(credentials="relay-token"))
    )
    run = SimpleNamespace(
        id="run-a",
        chat_id="chat-a",
        message_id="message-a",
        model_id="grok",
        harness_session_id="session-a",
    )
    monkeypatch.setattr(harness_runtime, "connection_for_run", lambda *_args: {})
    monkeypatch.setattr(harness_runtime, "_harness_worker_for_run", worker_for_run)
    monkeypatch.setattr(
        harness_runtime, "harness_worker_headers", lambda: {"x-key": "key"}
    )
    monkeypatch.setattr(harness_runtime, "HarnessClient", lambda *_args: Client())
    monkeypatch.setattr(harness_runtime, "HarnessRunExecutor", Executor)
    monkeypatch.setattr(
        harness_runtime, "get_event_emitter", lambda *_args, **_kwargs: None
    )
    with pytest.raises(
        harness_runtime.HarnessRuntimeError, match="provider unavailable"
    ):
        await harness_runtime.execute_harness_run(
            request=request,
            run=run,
            user=SimpleNamespace(id="user-a"),
            model={"id": "grok"},
            payload={
                "form_data": {
                    "messages": [{"role": "user", "content": "搜索今日的马斯克新闻"}]
                }
            },
            metadata={"dsh_native": True},
        )

    assert executor_options[0]["defer_relay_cleanup"] is False


@pytest.mark.asyncio
async def test_provider_title_event_stays_in_dsh_event_stream(monkeypatch):
    appended = []
    emitted = []
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.seen_dsh_seqs = set()
    executor.last_dsh_seq = -1
    executor.dsh_event_provenance = {}
    executor.latest_turn = None
    executor.target_turn = None
    executor.prompt_rpc_id = "prompt-a"
    executor.run = SimpleNamespace(chat_id="chat-a")

    async def append_event(event_type, data, **kwargs):
        appended.append((event_type, data, kwargs))

    async def emit(event):
        emitted.append(event)

    executor._append_event = append_event
    executor.event_emitter = emit
    monkeypatch.setattr(
        harness_runtime.Chats,
        "update_chat_title_if_current_in",
        lambda *_args, **_kwargs: pytest.fail("DSH must not write OpenWebUI titles"),
    )

    await executor._session_event(
        {
            "type": "session/title",
            "seq": 14,
            "data": {
                "title": "Inspect candidate runtime briefly",
                "source": {"kind": "provider"},
            },
        }
    )

    assert appended[0][0] == "session.title"
    assert emitted == []


@pytest.mark.asyncio
async def test_queued_native_turn_keeps_provider_live_until_queue_drains():
    appended = []
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.run = SimpleNamespace(harness_session_id="dsh-a")
    executor.prompt = SimpleNamespace(files=())
    executor.prompt_rpc_id = "prompt-a"
    executor.prompt_admitted = True
    executor.target_turn = 1
    executor.target_turn_end_seq = None
    executor.latest_turn = 1
    executor.turn_finished = False
    executor.turn_reason = {}
    executor.queue_items = []
    executor._queued_prompt_rpc_ids = set()
    executor._followup_turn_pending = False
    executor._replaying_history = False
    executor.projections = {}
    executor.projection_seqs = {}
    executor._late_prompt_grace_deadline = None
    executor.seen_dsh_seqs = set()
    executor.last_dsh_seq = -1
    executor.dsh_event_provenance = {}

    async def append_event(event_type, data, **kwargs):
        appended.append((event_type, data, kwargs))

    executor._append_event = append_event
    queued = {"source": {"kind": "user", "rpcId": "prompt-b"}}

    await executor._frame(
        "control",
        {"type": "projection", "sessionId": "dsh-a", "key": "inbox", "seq": 0,
         "value": {"next-turn": [queued], "next-step": []}},
    )
    await executor._session_event(
        {
            "seq": 1,
            "type": "turn/end",
            "data": {"turn": 1, "reason": {"kind": "completed"}},
        }
    )

    assert executor.turn_finished is False
    assert executor._followup_turn_pending is True

    await executor._session_event({"seq": 2, "type": "turn/start", "data": {"turn": 2}})
    await executor._session_event(
        {
            "seq": 3,
            "type": "user/message",
            "data": {"source": {"kind": "user", "rpcId": "prompt-b"}},
        }
    )
    executor.queue_items = []
    await executor._session_event(
        {
            "seq": 4,
            "type": "turn/end",
            "data": {"turn": 2, "reason": {"kind": "completed"}},
        }
    )

    assert executor.target_turn == 2
    assert executor.turn_finished is True
    assert any(
        event_type == "prompt.accepted" and data["rpc_id"] == "prompt-b"
        for event_type, data, _kwargs in appended
    )


@pytest.mark.asyncio
async def test_completed_native_turn_accepts_a_late_followup_before_cleanup(
    monkeypatch,
):
    appended = []
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.run = SimpleNamespace(harness_session_id="dsh-a")
    executor.prompt = SimpleNamespace(files=())
    executor.prompt_rpc_id = "prompt-a"
    executor.prompt_admitted = True
    executor.target_turn = 1
    executor.target_turn_end_seq = None
    executor.latest_turn = 1
    executor.turn_finished = False
    executor.turn_reason = {}
    executor.queue_items = []
    executor._queued_prompt_rpc_ids = {"prompt-b"}
    executor._followup_turn_pending = False
    executor._late_prompt_grace_deadline = None
    executor._replaying_history = False
    executor.seen_dsh_seqs = set()
    executor.last_dsh_seq = -1
    executor.dsh_event_provenance = {}
    executor._stream_queue = asyncio.Queue()

    async def append_event(event_type, data, **kwargs):
        appended.append((event_type, data, kwargs))

    async def frame(_stream, value):
        await executor._session_event(value["event"])

    executor._append_event = append_event
    executor._frame = frame
    monkeypatch.setattr(harness_runtime, "_LATE_PROMPT_GRACE_SECONDS", 0.2)

    await executor._session_event(
        {
            "seq": 1,
            "type": "turn/end",
            "data": {"turn": 1, "reason": {"kind": "completed"}},
        }
    )
    assert executor.turn_finished is True
    assert executor._late_prompt_grace_deadline is not None

    consumer = asyncio.create_task(executor._consume())
    await executor._stream_queue.put(
        (
            "mux",
            {"event": {"seq": 2, "type": "turn/start", "data": {"turn": 2}}},
            None,
        )
    )
    await executor._stream_queue.put(
        (
            "mux",
            {
                "event": {
                    "seq": 3,
                    "type": "user/message",
                    "data": {
                        "turn": 2,
                        "source": {"kind": "user", "rpcId": "prompt-b"},
                    },
                }
            },
            None,
        )
    )
    await executor._stream_queue.put(
        (
            "mux",
            {
                "event": {
                    "seq": 4,
                    "type": "turn/end",
                    "data": {"turn": 2, "reason": {"kind": "completed"}},
                }
            },
            None,
        )
    )
    await asyncio.wait_for(consumer, timeout=1)

    assert executor.target_turn == 2
    assert executor.turn_finished is True
    assert any(
        event_type == "prompt.accepted" and data["rpc_id"] == "prompt-b"
        for event_type, data, _kwargs in appended
    )


@pytest.mark.asyncio
async def test_failed_native_turn_does_not_wait_on_its_queue():
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.prompt_rpc_id = "prompt-a"
    executor.target_turn = 1
    executor.target_turn_end_seq = None
    executor.latest_turn = 1
    executor.turn_finished = False
    executor.turn_reason = {}
    executor.queue_items = [{"placement": "queued"}]
    executor._queued_prompt_rpc_ids = set()
    executor._followup_turn_pending = False
    executor._replaying_history = False
    executor.seen_dsh_seqs = set()
    executor.last_dsh_seq = -1
    executor.dsh_event_provenance = {}

    async def append_event(*_args, **_kwargs):
        return None

    executor._append_event = append_event
    await executor._session_event(
        {
            "seq": 1,
            "type": "turn/end",
            "data": {
                "turn": 1,
                "reason": {"kind": "error", "error": {"code": "UPSTREAM"}},
            },
        }
    )

    assert executor.turn_finished is True
    assert executor._followup_turn_pending is False


@pytest.mark.asyncio
async def test_openwebui_title_task_deduplicates_only_while_active(monkeypatch):
    calls = []
    chat_id = "draft-" + "a" * 32
    release = asyncio.Event()

    async def run_title_task(*args, **kwargs):
        calls.append((args, kwargs))
        await release.wait()

    monkeypatch.setattr(harness_runtime, "_run_openwebui_title_task", run_title_task)
    harness_runtime._openwebui_title_tasks.pop(chat_id, None)
    run = SimpleNamespace(chat_id=chat_id)
    try:
        harness_runtime._schedule_openwebui_title_task(
            SimpleNamespace(),
            SimpleNamespace(id="user-title"),
            run=run,
            model_id="grok",
            messages=[{"role": "user", "content": "hello"}],
        )
        first = harness_runtime._openwebui_title_tasks[chat_id]
        harness_runtime._schedule_openwebui_title_task(
            SimpleNamespace(),
            SimpleNamespace(id="user-title"),
            run=run,
            model_id="grok",
            messages=[{"role": "user", "content": "again"}],
        )
        assert harness_runtime._openwebui_title_tasks[chat_id] is first
        await asyncio.sleep(0)
        assert len(calls) == 1
        release.set()
        await first

        harness_runtime._schedule_openwebui_title_task(
            SimpleNamespace(),
            SimpleNamespace(id="user-title"),
            run=run,
            model_id="grok",
            messages=[{"role": "user", "content": "retry"}],
        )
        second = harness_runtime._openwebui_title_tasks[chat_id]
        assert second is not first
        await second
        assert len(calls) == 2
    finally:
        task = harness_runtime._openwebui_title_tasks.pop(chat_id, None)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_openwebui_title_task_uses_the_admitted_dsh_prompt(monkeypatch):
    from open_webui.routers import tasks

    generated = []
    prompt = [{"role": "user", "content": "summarize the runtime"}]
    monkeypatch.setattr(
        harness_runtime.Chats,
        "get_chat_title_by_id",
        lambda _chat_id: "New Chat",
    )
    monkeypatch.setattr(
        harness_runtime.Chats,
        "get_messages_map_by_chat_id",
        lambda _chat_id: pytest.fail(
            "DSH titles must not query an empty legacy transcript"
        ),
    )

    async def generate(*args, **kwargs):
        generated.append((args, kwargs))

    monkeypatch.setattr(tasks, "generate_and_persist_title", generate)

    await harness_runtime._run_openwebui_title_task(
        SimpleNamespace(),
        SimpleNamespace(id="user-title"),
        chat_id="draft-" + "b" * 32,
        model_id="grok",
        fallback_messages=prompt,
    )

    assert len(generated) == 1
    assert generated[0][1]["messages"] is prompt


@pytest.mark.asyncio
async def test_successful_native_turn_does_not_schedule_openwebui_title(monkeypatch):
    executor_options = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, _error_type, _error, _traceback):
            return False

    class Executor:
        def __init__(self, **kwargs):
            executor_options.append(kwargs)

        async def execute(self, _relay_token):
            return {"status": True}

    async def worker_for_run(_run):
        return "http://dsh-worker"

    request = SimpleNamespace(
        state=SimpleNamespace(token=SimpleNamespace(credentials="relay-token"))
    )
    run = SimpleNamespace(
        id="run-b",
        chat_id="chat-b",
        message_id="message-b",
        model_id="grok",
        harness_session_id="session-b",
    )
    monkeypatch.setattr(harness_runtime, "connection_for_run", lambda *_args: {})
    monkeypatch.setattr(harness_runtime, "_harness_worker_for_run", worker_for_run)
    monkeypatch.setattr(
        harness_runtime, "harness_worker_headers", lambda: {"x-key": "key"}
    )
    monkeypatch.setattr(harness_runtime, "HarnessClient", lambda *_args: Client())
    monkeypatch.setattr(harness_runtime, "HarnessRunExecutor", Executor)
    monkeypatch.setattr(
        harness_runtime, "get_event_emitter", lambda *_args, **_kwargs: None
    )
    result = await harness_runtime.execute_harness_run(
        request=request,
        run=run,
        user=SimpleNamespace(id="user-b"),
        model={"id": "grok"},
        payload={"form_data": {"messages": [{"role": "user", "content": "继续"}]}},
        metadata={"dsh_native": True},
    )

    assert result == {"status": True}
    assert executor_options[0]["defer_relay_cleanup"] is False

    result = await harness_runtime.execute_harness_run(
        request=request,
        run=run,
        user=SimpleNamespace(id="user-b"),
        model={"id": "grok"},
        payload={"form_data": {"messages": [{"role": "user", "content": "继续"}]}},
        metadata={"dsh_native": False},
    )

    assert result == {"status": True}
    assert executor_options[1]["defer_relay_cleanup"] is False
