import asyncio
from types import SimpleNamespace

import pytest

from open_webui.utils import agent_runtime, harness_runtime


def test_native_unmaterialized_draft_uses_the_existing_harness_session(monkeypatch):
    calls = []
    workspace = SimpleNamespace(
        id="workspace-a",
        terminal_id=None,
        policy_id="default",
    )
    session = SimpleNamespace(
        id="session-a",
        context_state={},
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
    monkeypatch.setattr(
        agent_runtime.Agents, "create_run", lambda **_kwargs: (run, False)
    )
    monkeypatch.setattr(agent_runtime, "encrypt_json", lambda _payload: "encrypted")

    result, created = agent_runtime.prepare_agent_run(
        user_id="user-a",
        chat_id="draft-" + "a" * 32,
        message_id="message-a",
        model_id="model-a",
        model={"id": "model-a"},
        form_data={"model": "model-a", "messages": []},
        metadata={
            "dsh_native": True,
            "dsh_unmaterialized_draft": True,
            "harness_session_id": "draft-" + "a" * 32,
        },
    )

    assert result is run
    assert created is False
    assert calls[0]["chat_id"] is None
    assert calls[0]["harness_session_id"] == "draft-" + "a" * 32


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


@pytest.mark.asyncio
async def test_runtime_title_accepts_only_a_rephrased_provider_title(monkeypatch):
    updates = []
    emitted = []
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.run = SimpleNamespace(id="run-a", chat_id="chat-a")
    executor._title_prompt_candidates = ("今天的马斯克新闻",)

    async def emit(event):
        emitted.append(event)

    executor.event_emitter = emit
    monkeypatch.setattr(
        harness_runtime.Chats,
        "update_chat_title_if_current_in",
        lambda chat_id, title, _current_titles: (
            updates.append((chat_id, title)) or object()
        ),
    )

    await executor._title({"title": "临时标题", "source": {"kind": "fallback"}})
    await executor._title({"title": "今天的马斯克新闻", "source": {"kind": "provider"}})
    await executor._title(
        {"title": "马斯克今日动态汇总", "source": {"kind": "provider"}}
    )

    assert updates == [("chat-a", "马斯克今日动态汇总")]
    assert emitted == [{"type": "chat:title", "data": "马斯克今日动态汇总"}]


@pytest.mark.asyncio
async def test_runtime_title_does_not_emit_when_conditional_write_loses(monkeypatch):
    updates = []
    emitted = []
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.run = SimpleNamespace(id="run-a", chat_id="chat-a")
    executor._title_prompt_candidates = ("今天的马斯克新闻",)

    async def emit(event):
        emitted.append(event)

    executor.event_emitter = emit

    def reject_title(chat_id, title, _current_titles):
        updates.append((chat_id, title))
        return None

    monkeypatch.setattr(
        harness_runtime.Chats,
        "update_chat_title_if_current_in",
        reject_title,
    )

    await executor._title(
        {"title": "马斯克今日动态汇总", "source": {"kind": "provider"}}
    )

    assert updates == [("chat-a", "马斯克今日动态汇总")]
    assert emitted == []


@pytest.mark.asyncio
async def test_failed_native_turn_still_schedules_provider_title_reconciliation(
    monkeypatch,
):
    scheduled = []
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
    monkeypatch.setattr(
        harness_runtime,
        "_schedule_dsh_title_reconciliation",
        lambda **kwargs: scheduled.append(kwargs) or True,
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
            metadata={"dsh_native": True, "dsh_title_expected": True},
        )

    assert len(scheduled) == 1
    assert executor_options[0]["defer_relay_cleanup"] is True
    assert scheduled[0]["run"] is run
    assert scheduled[0]["base_url"] == "http://dsh-worker"
    assert scheduled[0]["candidates"] == ("搜索今日的马斯克新闻",)
    assert scheduled[0]["cleanup_relay"] is True


@pytest.mark.asyncio
async def test_title_reconciliation_cleans_relay_after_provider_title(monkeypatch):
    lifecycle = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, _error_type, _error, _traceback):
            return False

        async def rpc(self, method, _payload, **_kwargs):
            assert method == "session.history"
            lifecycle.append("history")
            return {
                "events": [
                    {
                        "event": {
                            "type": "session/title",
                            "data": {
                                "title": "马斯克新闻速览",
                                "source": {"kind": "provider"},
                            },
                        },
                    }
                ]
            }

    async def cleanup(**kwargs):
        lifecycle.append(("cleanup", kwargs["run_id"], kwargs["user_id"]))
        return True

    def update(chat_id, title, _current_titles):
        lifecycle.append(("title", chat_id, title))
        return object()

    monkeypatch.setattr(harness_runtime, "HarnessClient", lambda *_args: Client())
    monkeypatch.setattr(harness_runtime, "_cleanup_deferred_title_relay", cleanup)
    monkeypatch.setattr(
        harness_runtime.Chats,
        "update_chat_title_if_current_in",
        update,
    )

    await harness_runtime._reconcile_dsh_title(
        task_key="run-title",
        chat_id="chat-title",
        session_id="session-title",
        base_url="http://dsh-worker",
        headers={"x-key": "key"},
        candidates=("搜索今日的马斯克新闻",),
        user_id="user-title",
        cleanup_relay=True,
    )

    assert lifecycle == [
        "history",
        ("title", "chat-title", "马斯克新闻速览"),
        ("cleanup", "run-title", "user-title"),
    ]


@pytest.mark.asyncio
async def test_title_reconciliation_retries_dsh_provider_once(monkeypatch):
    lifecycle = []
    histories = iter(
        (
            {
                "events": [
                    {
                        "event": {
                            "type": "session/title",
                            "data": {
                                "title": "搜索今日的马斯克新闻",
                                "source": {"kind": "fallback"},
                            },
                        }
                    }
                ]
            },
            {
                "events": [
                    {
                        "event": {
                            "type": "session/title",
                            "data": {
                                "title": "马斯克今日动态",
                                "source": {"kind": "provider"},
                            },
                        }
                    }
                ]
            },
        )
    )

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, _error_type, _error, _traceback):
            return False

        async def rpc(self, method, payload, **_kwargs):
            lifecycle.append((method, payload))
            if method == "session.history":
                return next(histories)
            assert method == "session.refreshTitle"
            return {"title": "马斯克今日动态", "seq": 12}

    def update(chat_id, title, _current_titles):
        lifecycle.append(("title", chat_id, title))
        return object()

    monkeypatch.setattr(harness_runtime, "HarnessClient", lambda *_args: Client())
    monkeypatch.setattr(harness_runtime, "_DSH_TITLE_AUTOMATIC_GRACE_SECONDS", 0)
    monkeypatch.setattr(harness_runtime, "_DSH_TITLE_RECONCILE_POLL_SECONDS", 0)
    monkeypatch.setattr(
        harness_runtime.Chats,
        "update_chat_title_if_current_in",
        update,
    )

    await harness_runtime._reconcile_dsh_title(
        task_key="run-retry-title",
        chat_id="chat-retry-title",
        session_id="session-retry-title",
        base_url="http://dsh-worker",
        headers={"x-key": "key"},
        candidates=("搜索今日的马斯克新闻",),
        user_id="user-title",
        cleanup_relay=False,
    )

    assert lifecycle == [
        (
            "session.history",
            {"sessionId": "session-retry-title", "maxMessages": 200},
        ),
        ("session.refreshTitle", {"sessionId": "session-retry-title"}),
        (
            "session.history",
            {"sessionId": "session-retry-title", "maxMessages": 200},
        ),
        ("title", "chat-retry-title", "马斯克今日动态"),
    ]


@pytest.mark.asyncio
async def test_title_reconciliation_never_unpins_a_user_title(monkeypatch):
    calls = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, _error_type, _error, _traceback):
            return False

        async def rpc(self, method, _payload, **_kwargs):
            calls.append(method)
            assert method == "session.history"
            return {
                "events": [
                    {
                        "event": {
                            "type": "session/title",
                            "data": {
                                "title": "用户命名",
                                "source": {"kind": "user"},
                            },
                        }
                    }
                ]
            }

    monkeypatch.setattr(harness_runtime, "HarnessClient", lambda *_args: Client())
    monkeypatch.setattr(harness_runtime, "_DSH_TITLE_AUTOMATIC_GRACE_SECONDS", 0)

    await harness_runtime._reconcile_dsh_title(
        task_key="run-user-title",
        chat_id="chat-user-title",
        session_id="session-user-title",
        base_url="http://dsh-worker",
        headers={"x-key": "key"},
        candidates=("原始问题",),
        user_id="user-title",
        cleanup_relay=False,
    )

    assert calls == ["session.history"]


@pytest.mark.asyncio
async def test_deferred_title_cleanup_waits_for_dispatcher_terminal_state(monkeypatch):
    lifecycle = []
    statuses = iter(("running", "completed"))

    def get_run(run_id, *, user_id):
        status = next(statuses)
        lifecycle.append(("status", status, run_id, user_id))
        return SimpleNamespace(
            id=run_id,
            session_id="session-title",
            status=status,
        )

    async def unset(_client, *, rpc_scope, run):
        lifecycle.append(("unset", rpc_scope, run.status))

    async def clear(*, run, user_id, origin_run_id):
        lifecycle.append(("clear", run.status, user_id, origin_run_id))

    monkeypatch.setattr(harness_runtime.Agents, "get_run", get_run)
    monkeypatch.setattr(
        harness_runtime.Agents,
        "has_active_provider_jobs",
        lambda user_id, *, run_id: lifecycle.append(("jobs", user_id, run_id)) or False,
    )
    monkeypatch.setattr(harness_runtime, "_unset_harness_run_relay_resources", unset)
    monkeypatch.setattr(harness_runtime, "_clear_harness_run_marker", clear)
    monkeypatch.setattr(harness_runtime, "_DSH_TITLE_CLEANUP_POLL_SECONDS", 0)

    assert await harness_runtime._cleanup_deferred_title_relay(
        client=object(),
        run_id="run-title",
        user_id="user-title",
    )
    assert lifecycle == [
        ("status", "running", "run-title", "user-title"),
        ("status", "completed", "run-title", "user-title"),
        ("jobs", "user-title", "run-title"),
        ("unset", "agent-run:run-title", "completed"),
        ("clear", "completed", "user-title", "run-title"),
    ]


@pytest.mark.asyncio
async def test_dispatcher_cleanup_does_not_delete_a_live_title_route(monkeypatch):
    release = asyncio.Event()
    title_task = asyncio.create_task(release.wait())
    harness_runtime._dsh_title_reconcile_tasks["run-title"] = title_task

    def unexpected_get_run(*_args, **_kwargs):
        raise AssertionError("the live title reader must retain cleanup ownership")

    monkeypatch.setattr(harness_runtime.Agents, "get_run", unexpected_get_run)
    try:
        assert not await harness_runtime.cleanup_harness_run_relay_resources(
            request=SimpleNamespace(),
            run_id="run-title",
        )
    finally:
        release.set()
        await title_task
        harness_runtime._dsh_title_reconcile_tasks.pop("run-title", None)


@pytest.mark.asyncio
async def test_dispatcher_cleanup_recovers_after_title_cleanup_timeout(monkeypatch):
    lifecycle = []
    run = SimpleNamespace(
        id="run-title",
        user_id="user-title",
        session_id="session-title",
        status="running",
    )

    monkeypatch.setattr(
        harness_runtime.Agents,
        "get_run",
        lambda run_id, **_kwargs: run,
    )
    monkeypatch.setattr(
        harness_runtime.Agents,
        "has_active_provider_jobs",
        lambda _user_id, *, run_id: False,
    )
    monkeypatch.setattr(harness_runtime, "_DSH_TITLE_CLEANUP_WAIT_SECONDS", 0)

    async def unset(_client, *, rpc_scope, run):
        lifecycle.append(("unset", rpc_scope, run.status))

    async def clear(*, run, user_id, origin_run_id):
        lifecycle.append(("clear", run.status, user_id, origin_run_id))

    monkeypatch.setattr(harness_runtime, "_unset_harness_run_relay_resources", unset)
    monkeypatch.setattr(harness_runtime, "_clear_harness_run_marker", clear)

    # The title-owned path times out while the dispatcher has not committed
    # the terminal state yet. It leaves both resources and marker intact.
    assert not await harness_runtime._cleanup_deferred_title_relay(
        client=object(),
        run_id=run.id,
        user_id=run.user_id,
    )
    assert lifecycle == []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, _error_type, _error, _traceback):
            return False

    run.status = "completed"
    monkeypatch.setattr(
        harness_runtime.Users,
        "get_user_by_id",
        lambda user_id: SimpleNamespace(id=user_id),
    )
    monkeypatch.setattr(
        harness_runtime,
        "_harness_worker_for_run",
        lambda _run: asyncio.sleep(0, result="http://dsh-worker"),
    )
    monkeypatch.setattr(harness_runtime, "harness_worker_headers", lambda: {})
    monkeypatch.setattr(harness_runtime, "HarnessClient", lambda *_args: Client())

    assert await harness_runtime.cleanup_harness_run_relay_resources(
        request=SimpleNamespace(),
        run_id=run.id,
    )
    assert lifecycle == [
        ("unset", "agent-run:run-title", "completed"),
        ("clear", "completed", "user-title", "run-title"),
    ]


@pytest.mark.asyncio
async def test_continuation_does_not_start_title_reconciliation(monkeypatch):
    scheduled = []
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
        config={"expects_session_title": False},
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
    monkeypatch.setattr(
        harness_runtime,
        "_schedule_dsh_title_reconciliation",
        lambda **kwargs: scheduled.append(kwargs) or True,
    )

    result = await harness_runtime.execute_harness_run(
        request=request,
        run=run,
        user=SimpleNamespace(id="user-b"),
        model={"id": "grok"},
        payload={"form_data": {"messages": [{"role": "user", "content": "继续"}]}},
        metadata={"dsh_native": True, "dsh_title_expected": False},
    )

    assert result == {"status": True}
    assert executor_options[0]["defer_relay_cleanup"] is False
    assert scheduled == []
