"""Flash children keep the parent run owner and use authorized native routing."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from open_webui.routers import agents, dsh_web
from open_webui.utils import harness_runtime
from open_webui.utils.auth import decode_token


class Run(SimpleNamespace):
    def model_copy(self, *, update):
        return Run(**{**vars(self), **update})


def flash_model(model_id="Managed Flash", native_id="deepseek-flash"):
    return {
        "id": model_id,
        "name": "Managed Flash",
        "catalogProvider": "deepseek",
        "catalogModelId": native_id,
        "api_type": "openai-completions",
        "urlIdx": 0,
    }


def child_model(choice, model_id=None):
    provider, protocol = {
        "gpt-6.1-sol": ("openai", "openai-responses"),
        "claude-sonnet-5-5": ("anthropic", "anthropic-messages"),
    }[choice]
    return {
        "id": model_id or choice, "name": choice,
        "catalogProvider": provider, "catalogModelId": choice,
        "api_type": protocol, "urlIdx": 0,
    }


@pytest.fixture
def run():
    return Run(
        id="run-parent", user_id="member", model_id="claude-opus-5.5",
        protocol="anthropic-messages", status="running", finished_at=None,
        session_id="agent-session", harness_session_id="native-parent",
        chat_id="chat-parent", message_id="message-parent",
    )


@pytest.fixture
def user():
    return SimpleNamespace(id="member", role="user", settings={})


@pytest.fixture
def relay_request():
    return SimpleNamespace(
        headers={}, state=SimpleNamespace(),
        app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
            OPENAI_API_BASE_URLS=["https://new-api.example/v1"],
            OPENAI_API_CONFIGS={},
        ))),
    )


@pytest.fixture
def admission(monkeypatch, run):
    monkeypatch.setattr(agents, "_relay_claims", lambda _: {"agent_run_id": run.id})
    monkeypatch.setattr(agents.Agents, "get_run", lambda *_args, **_kwargs: run)
    monkeypatch.setattr(agents, "load_agent_run_payload", lambda _: {"metadata": {}})
    credit = []
    access = []
    monkeypatch.setattr(agents, "ensure_sufficient_credit", lambda *args, **kwargs: credit.append(args[0]))
    monkeypatch.setattr(agents.Models, "get_model_by_id", lambda model_id: {"id": model_id})
    monkeypatch.setattr(agents, "check_model_access", lambda _user, model, **kwargs: access.append(model["id"]))
    monkeypatch.setattr(agents, "BYPASS_MODEL_ACCESS_CONTROL", False)
    return credit, access


@pytest.mark.parametrize("catalog_id", ["deepseek-flash", "deepseek-v4-flash"])
def test_flash_model_is_resolved_only_from_the_current_authorized_catalog(monkeypatch, relay_request, user, catalog_id):
    model = flash_model(native_id=catalog_id)
    calls = []

    def catalog(_request, _user, *, include_images):
        calls.append((_user.id, include_images))
        return {model["id"]: model}

    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", catalog)
    assert harness_runtime.authorized_flash_child_model(relay_request, user) == (model["id"], model)
    assert calls == [(user.id, False)]


@pytest.mark.parametrize("change", [{"catalogProvider": "openai"}, {"catalogModelId": "deepseek-pro"}, {"api_type": "anthropic-messages"}])
def test_a_similar_name_or_wrong_protocol_cannot_grant_the_flash_route(monkeypatch, relay_request, user, change):
    model = {**flash_model(), **change}
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {model["id"]: model})
    assert harness_runtime.authorized_flash_child_model(relay_request, user) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("parent_protocol,parent_model", [("anthropic-messages", "claude-opus-5.5"), ("openai-completions", "deepseek-pro")])
async def test_provider_setup_binds_the_original_parent_and_an_independent_flash_route(monkeypatch, relay_request, run, user, parent_protocol, parent_model):
    run.protocol, run.model_id = parent_protocol, parent_model
    model = flash_model(native_id="deepseek-v4-flash")
    gpt_model = child_model("gpt-6.1-sol")
    claude_model = child_model("claude-sonnet-5-5")
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {
        model["id"]: model, gpt_model["id"]: gpt_model, claude_model["id"]: claude_model,
    })
    calls = []

    async def rpc(method, payload, **kwargs):
        calls.append((method, payload))
        return {}

    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.request, executor.run, executor.user = relay_request, run, user
    executor.model = {
        "id": parent_model, "urlIdx": 0,
        "catalogProvider": "anthropic" if parent_protocol == "anthropic-messages" else "deepseek",
    }
    executor.form_data, executor.metadata, executor.connection = {}, {}, {}
    executor.client = SimpleNamespace(rpc=rpc)
    executor._refresh_provider_identity()
    executor._settings_namespace = AsyncMock(return_value={"revision": 1})
    await executor._configure_provider("signed-run-token")

    write = next(payload for method, payload in calls if method == "settings.mutate")
    profiles = {op["path"][1]: op["value"] for op in write["ops"] if op["op"] == "set"}
    parent = profiles[executor.provider]
    child = profiles[harness_runtime.harness_flash_provider_name(run.id)]
    gpt = profiles[harness_runtime.harness_child_provider_name(run.id, "gpt-6.1-sol")]
    claude = profiles[harness_runtime.harness_child_provider_name(run.id, "claude-sonnet-5-5")]
    assert parent["api"] == parent_protocol
    assert parent["models"][0]["id"] == parent_model
    assert child["api"] == "openai-completions"
    assert child["catalogProvider"] == "deepseek"
    assert child["models"][0]["id"] == "deepseek-flash"
    assert child["models"][0]["requestModelId"] == "deepseek-v4-flash"
    assert child["apiKeyEnv"] == executor.credential_ref
    assert child["apiKeyEnv"] != "WANGLAB_DSH_CATALOG_ONLY"
    assert child["headers"] == {"X-Wanglab-Agent-Run-Id": run.id, "X-Wanglab-Child-Model-Id": model["id"]}
    assert gpt["api"] == "openai-responses" and gpt["catalogProvider"] == "openai"
    assert gpt["models"][0]["requestModelId"] == "gpt-6.1-sol"
    assert claude["api"] == "anthropic-messages" and claude["catalogProvider"] == "anthropic"
    assert claude["models"][0]["requestModelId"] == "claude-sonnet-5-5"
    assert all(profile["apiKeyEnv"] == executor.credential_ref for profile in (child, gpt, claude))
    assert {route["model"] for route in next(payload for method, payload in calls if method == "session.bindModel")["subagentModels"]} == {"deepseek-flash", "gpt-6.1-sol", "claude-sonnet-5-5"}
    search_ref = harness_runtime.harness_search_credential_ref(f"{run.id}-flash")
    search_credential = next(payload for method, payload in calls if method == "credentials.set" and payload["ref"] == search_ref)
    claims = decode_token(search_credential["value"])
    assert claims["agent_run_id"] == run.id
    assert claims["search_model_id"] == "deepseek-flash"
    assert claims["search_child_model_id"] == model["id"]
    assert claims["search_protocol"] == "anthropic-messages"
    binding = next(payload for method, payload in calls if method == "session.bindModel")
    assert binding["selection"] == {"provider": executor.provider, "model": parent_model}
    assert (run.model_id, run.protocol) == (parent_model, parent_protocol)


@pytest.mark.asyncio
async def test_no_authorized_candidates_binds_an_empty_grant_and_removes_child_profiles(monkeypatch, relay_request, run, user):
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {})
    calls = []
    async def rpc(method, payload, **kwargs):
        calls.append((method, payload))
        return {}
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.request, executor.run, executor.user = relay_request, run, user
    executor.model = {"id": run.model_id, "urlIdx": 0, "catalogProvider": "anthropic"}
    executor.form_data, executor.metadata, executor.connection = {}, {}, {}
    executor.client = SimpleNamespace(rpc=rpc)
    executor._refresh_provider_identity()
    executor._settings_namespace = AsyncMock(return_value={"revision": 1})
    await executor._configure_provider("signed-run-token")
    binding = next(payload for method, payload in calls if method == "session.bindModel")
    assert binding["subagentModels"] == []
    write = next(payload for method, payload in calls if method == "settings.mutate")
    assert {op["path"][1] for op in write["ops"] if op["op"] == "unset"} == {
        harness_runtime.harness_child_provider_name(run.id, choice)
        for choice in harness_runtime.SUBAGENT_MODEL_CHOICES
    }


@pytest.mark.asyncio
async def test_live_catalog_grants_are_account_scoped_and_relay_revocation_is_immediate(monkeypatch, relay_request, run, user, admission):
    first = child_model("gpt-6.1-sol", "Tenant A GPT")
    second = child_model("claude-sonnet-5-5", "Tenant B Claude")
    catalogs = {user.id: {first["id"]: first}, "other-member": {second["id"]: second}}
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda _request, owner, **kwargs: catalogs[owner.id])
    other = SimpleNamespace(id="other-member", role="user", settings={})
    assert [choice for choice, *_ in harness_runtime.authorized_subagent_child_models(relay_request, user)] == ["gpt-6.1-sol"]
    assert [choice for choice, *_ in harness_runtime.authorized_subagent_child_models(relay_request, other)] == ["claude-sonnet-5-5"]
    relay_request.headers = {"x-wanglab-child-model-id": first["id"]}
    for owner in (other, user):
        if owner is user:
            catalogs[user.id] = {}
        with pytest.raises(HTTPException) as error:
            await agents._relay_run_and_model(relay_request, owner, requested_model="gpt-6.1-sol", run_header=run.id)
        assert error.value.status_code == 404
    assert admission[1] == []


@pytest.mark.asyncio
async def test_child_relay_uses_flash_protocol_without_mutating_the_parent_run(monkeypatch, relay_request, run, user, admission):
    model = flash_model(native_id="deepseek-v4-flash")
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {model["id"]: model})
    relay_request.headers = {"x-wanglab-child-model-id": model["id"]}
    relay_run, resolved, direct = await agents._relay_run_and_model(
        relay_request, user, requested_model="deepseek-v4-flash", run_header=run.id,
    )
    assert relay_run.id == run.id
    assert relay_run.model_id == model["id"]
    assert relay_run.protocol == "openai-completions"
    assert resolved is model and direct is False
    assert run.model_id == "claude-opus-5.5"
    assert run.protocol == "anthropic-messages"
    assert admission == ([user.id], [model["id"]])


@pytest.mark.asyncio
@pytest.mark.parametrize(("choice", "protocol"), [("gpt-6.1-sol", "openai-responses"), ("claude-sonnet-5-5", "anthropic-messages")])
async def test_other_child_relays_use_their_authorized_native_protocol(monkeypatch, relay_request, run, user, admission, choice, protocol):
    model = child_model(choice)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {model["id"]: model})
    relay_request.headers = {"x-wanglab-child-model-id": model["id"]}
    relay_run, resolved, direct = await agents._relay_run_and_model(
        relay_request, user, requested_model=choice, run_header=run.id,
    )
    assert relay_run.protocol == protocol and relay_run.model_id == model["id"]
    assert resolved is model and direct is False
    assert run.protocol == "anthropic-messages" and run.model_id == "claude-opus-5.5"
    assert admission == ([user.id], [model["id"]])


@pytest.mark.asyncio
async def test_flash_search_uses_signed_child_identity_and_current_authorization(monkeypatch, relay_request, run, user, admission):
    model = flash_model(native_id="deepseek-v4-flash")
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {model["id"]: model})
    monkeypatch.setattr(agents, "_relay_claims", lambda _: {
        "agent_run_id": run.id, "search_child_model_id": model["id"],
    })
    relay_run, resolved, _ = await agents._relay_run_and_model(
        relay_request, user, requested_model="deepseek-flash", run_header=run.id,
    )
    assert relay_run.model_id == model["id"] and resolved is model
    relay_request.headers = {"x-wanglab-child-model-id": "wrong"}
    with pytest.raises(HTTPException) as error:
        await agents._relay_run_and_model(relay_request, user, requested_model="deepseek-flash", run_header=run.id)
    assert error.value.status_code == 403
    relay_request.headers = {}
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {})
    with pytest.raises(HTTPException) as error:
        await agents._relay_run_and_model(relay_request, user, requested_model="deepseek-flash", run_header=run.id)
    assert error.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("authorized,header,wire", [(False, "Managed Flash", "deepseek-flash"), (True, "another-model", "deepseek-flash"), (True, "Managed Flash", "claude-opus-5.5")])
async def test_ungranted_child_models_and_wire_mismatches_are_rejected(monkeypatch, relay_request, run, user, admission, authorized, header, wire):
    model = flash_model()
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {model["id"]: model} if authorized else {})
    relay_request.headers = {"x-wanglab-child-model-id": header}
    with pytest.raises(HTTPException) as error:
        await agents._relay_run_and_model(relay_request, user, requested_model=wire, run_header=run.id)
    assert error.value.status_code in {400, 404}
    assert admission[1] == []


@pytest.mark.asyncio
async def test_flash_native_forwarding_and_cancelled_stream_keep_the_child_billing_identity(monkeypatch, relay_request, run, user, admission):
    model = flash_model(native_id="deepseek-v4-flash")
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {model["id"]: model})
    relay_request.headers = {"x-wanglab-child-model-id": model["id"]}
    relay_run, _, _ = await agents._relay_run_and_model(relay_request, user, requested_model="deepseek-v4-flash", run_header=run.id)
    remembered, recorded = [], []
    monkeypatch.setattr(agents.Agents, "record_usage", lambda **kwargs: recorded.append(kwargs))
    monkeypatch.setattr(agents, "_wake_pending_relay_reconcile", lambda: None)
    connection = AsyncMock(return_value=("https://new-api.example/v1", "private-provider-key", {}, "deepseek-v4-flash"))
    monkeypatch.setattr(agents, "_resolve_native_relay_connection", connection)
    monkeypatch.setattr(agents, "get_headers_and_cookies", AsyncMock(return_value=({}, {})))
    closed = []

    async def chunks():
        yield b'data: {"id":"response-flash","choices":[{"delta":{"content":"partial"}}]}\n\n'
        await asyncio.Event().wait()

    upstream = SimpleNamespace(status=200, headers={"Content-Type": "text/event-stream", "x-request-id": "request-flash"}, content=SimpleNamespace(iter_any=chunks), close=lambda: closed.append(True))
    post = AsyncMock(return_value=upstream)
    monkeypatch.setattr(agents, "_get_relay_http_session", AsyncMock(return_value=SimpleNamespace(post=post)))
    async def remember(_request, _upstream, **kwargs):
        remembered.append(kwargs)
        return "request-flash"
    monkeypatch.setattr(agents, "_remember_relay_request", remember)
    response = await agents._native_openai_completions_relay(relay_request, {"model": "deepseek-flash", "messages": []}, relay_run, model, user, request_purpose=None)
    stream = response.body_iterator
    await anext(stream)
    await stream.aclose()
    assert closed == [True]
    assert connection.await_args.args[1] == model["id"]
    assert post.await_args.kwargs["json"]["model"] == "deepseek-v4-flash"
    assert remembered[0]["model_id"] == model["id"]
    assert recorded[0]["run_id"] == run.id
    assert recorded[0]["provider_usage"]["wanglab_credit_model_id"] == model["id"]
    assert recorded[0]["provider_usage"]["new_api_request_id"] == "request-flash"
    assert recorded[0]["provider_usage"]["new_api_billing_pending"] is True


@pytest.mark.asyncio
async def test_run_cleanup_removes_parent_and_child_providers_and_owned_credentials(monkeypatch, run):
    calls = []
    async def rpc(method, payload, **kwargs):
        calls.append((method, payload))
        return {}
    monkeypatch.setattr(harness_runtime, "_harness_settings_namespace", AsyncMock(return_value={"revision": 2}))
    await harness_runtime._unset_harness_run_relay_resources(SimpleNamespace(rpc=rpc), rpc_scope="cleanup", run=run)
    write = next(payload for method, payload in calls if method == "settings.mutate")
    assert {op["path"][1] for op in write["ops"]} == {
        "wanglab-run-run-parent", "wanglab-run-run-parent-flash",
        "wanglab-run-run-parent-gpt-6.1-sol", "wanglab-run-run-parent-claude-sonnet-5-5",
    }
    assert harness_runtime.harness_provider_run_id("wanglab-run-run-parent-claude-sonnet-5-5") == run.id
    assert harness_runtime.harness_provider_run_id("wanglab-run-my-hyphenated-id-gpt-6.1-sol") == "my-hyphenated-id"
    assert harness_runtime.harness_provider_run_id("wanglab-run-run-parent-flash") == run.id
    assert harness_runtime.harness_search_credential_ref(f"{run.id}-flash") in {
        payload["ref"] for method, payload in calls if method == "credentials.unset"
    }


@pytest.mark.parametrize("saved,expected_first,expected_effort", [
    ({"model": "claude-sonnet-5-5", "reasoning_effort": "xhigh"}, "claude-sonnet-5-5", "xhigh"),
    # Flash offers no medium level, so the saved level is dropped, not sent.
    ({"model": "deepseek-flash", "reasoning_effort": "medium"}, "deepseek-flash", None),
    # A saved model the account cannot use falls back to the default order.
    ({"model": "gpt-6.1-sol", "reasoning_effort": "high"}, "deepseek-flash", None),
    ({"model": "unknown-model"}, "deepseek-flash", None),
])
def test_saved_subagent_preference_orders_only_authorized_routes(saved, expected_first, expected_effort):
    user = SimpleNamespace(id="member", settings={"wangh": {"subagent_model": saved}})
    routes = [
        {"provider": "wanglab-run-r-flash", "model": "deepseek-flash"},
        {"provider": "wanglab-run-r-claude-sonnet-5-5", "model": "claude-sonnet-5-5"},
    ]
    ordered = harness_runtime.order_subagent_routes(routes, user)
    assert ordered[0]["model"] == expected_first
    assert ordered[0].get("reasoningEffort") == expected_effort
    assert sorted(route["model"] for route in ordered) == sorted(route["model"] for route in routes)
    assert all("reasoningEffort" not in route for route in ordered[1:])
    assert all("reasoningEffort" not in route for route in routes)


@pytest.mark.asyncio
async def test_bound_default_child_route_follows_each_accounts_saved_preference(monkeypatch, relay_request, run):
    model = flash_model()
    claude = child_model("claude-sonnet-5-5")
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {
        model["id"]: model, claude["id"]: claude,
    })
    stored = {
        "member": SimpleNamespace(id="member", role="user", settings={"wangh": {"subagent_model": {
            "model": "claude-sonnet-5-5", "reasoning_effort": "high"}}}),
        "other": SimpleNamespace(id="other", role="user", settings={}),
    }
    monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", lambda user_id: stored[user_id])

    async def bound(owner):
        calls = []

        async def rpc(method, payload, **kwargs):
            calls.append((method, payload))
            return {}

        executor = object.__new__(harness_runtime.HarnessRunExecutor)
        executor.request, executor.run = relay_request, run.model_copy(update={"user_id": owner.id})
        executor.user = owner
        executor.model = {"id": run.model_id, "urlIdx": 0, "catalogProvider": "anthropic"}
        executor.form_data, executor.metadata, executor.connection = {}, {}, {}
        executor.client = SimpleNamespace(rpc=rpc)
        executor._refresh_provider_identity()
        executor._settings_namespace = AsyncMock(return_value={"revision": 1})
        await executor._configure_provider("signed-run-token")
        return next(payload for method, payload in calls if method == "session.bindModel")["subagentModels"]

    member = await bound(stored["member"])
    other = await bound(stored["other"])
    assert member[0] == {
        "provider": harness_runtime.harness_child_provider_name(run.id, "claude-sonnet-5-5"),
        "model": "claude-sonnet-5-5", "reasoningEffort": "high",
    }
    assert [route["model"] for route in other] == ["deepseek-flash", "claude-sonnet-5-5"]
    assert all("reasoningEffort" not in route for route in other)
