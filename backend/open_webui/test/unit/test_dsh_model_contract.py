import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from open_webui.routers import dsh_web

_persisted_catalog_rows = []


@pytest.mark.asyncio
async def test_workspace_retarget_carries_existing_catalog_scope_off_event_loop(monkeypatch):
    import threading

    owner_thread = threading.get_ident()
    user = SimpleNamespace(id="owner-a")
    context = _model_context()
    request = _surface_request()

    async def resolve(*_args):
        return context

    def metadata(given_request, given_user):
        assert threading.get_ident() != owner_thread
        assert (given_request, given_user) == (request, user)
        return {"cache_key": "existing-owner-key", "cache_revision": "existing-authorized-revision"}

    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", lambda *_args: {"chatId": "chat-a"})
    monkeypatch.setattr(dsh_web, "_embedded_model_directory_scope", metadata)
    monkeypatch.setattr(dsh_web, "_embedded_model_metadata", lambda *_args: pytest.fail("Workspace binding must not construct display metadata"))
    assert await dsh_web.dsh_chat_workspace(request, "chat-a", user) == {
        "chatId": "chat-a",
        "modelDirectoryCacheKey": "existing-owner-key",
        "modelDirectoryRevision": "existing-authorized-revision",
    }


@pytest.fixture(autouse=True)
def _allow_test_catalog_models(monkeypatch):
    """Keep catalog-shape tests independent from the application database."""

    monkeypatch.setattr(
        dsh_web, "get_filtered_models", lambda models, _user: list(models)
    )
    _persisted_catalog_rows.clear()
    dsh_web._authorized_model_catalog_cache.clear()
    monkeypatch.setattr(dsh_web.Models, "get_all_models", lambda: list(_persisted_catalog_rows))


@pytest.fixture(autouse=True)
def _terminal_policy(monkeypatch):
    async def sandbox_mode(*_args):
        return "workspace-write"

    monkeypatch.setattr(dsh_web, "_terminal_sandbox_mode", sandbox_mode)


@pytest.fixture
def _workspace_project(monkeypatch):
    project = SimpleNamespace(id=42, user_id="user-a", name="Research")
    monkeypatch.setattr(dsh_web, "_embedded_model_directory_scope", lambda *_args: {
        "cache_key": "existing-owner-key", "cache_revision": "existing-authorized-revision",
    })
    monkeypatch.setattr(
        dsh_web.Projects,
        "get_project_by_id",
        lambda project_id, user_id: (
            project if project_id == project.id and user_id == project.user_id else None
        ),
    )
    monkeypatch.setattr(
        dsh_web,
        "_ensure_project_folder",
        lambda _user_id, project_id, _name, **_kwargs: SimpleNamespace(
            id="folder-project" if project_id == 42 else f"folder-project-{project_id}",
            name="Research",
            parent_id=None,
            meta={dsh_web._WANGH_PROJECT_FOLDER_KEY: project_id},
        ),
    )
    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [
            SimpleNamespace(
                id="folder-project",
                name="Research",
                parent_id=None,
                meta={dsh_web._WANGH_PROJECT_FOLDER_KEY: 42},
            )
        ],
    )


class _TerminalLeaseRedis:
    """Small Redis script double for cross-worker terminal lease tests."""

    def __init__(self):
        self.values = {}

    async def set(self, key, value, *, ex=None, nx=False):
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    async def get(self, key):
        return self.values.get(key)

    async def eval(self, script, _key_count, key, *args):
        current = self.values.get(key)
        if script == dsh_web._TERMINAL_COMPARE_DELETE_SCRIPT:
            if current not in args:
                return 0
            self.values.pop(key, None)
            return 1
        if script == dsh_web._TERMINAL_ATTACH_SCRIPT:
            expected, replacement, _ttl = args
            if current != expected:
                return 0
            self.values[key] = replacement
            return 1
        if script == dsh_web._TERMINAL_REFRESH_SCRIPT:
            expected, _ttl = args
            return int(current == expected)
        raise AssertionError("unexpected Redis script")


def _request(models, *, connections=None):
    _persisted_catalog_rows.clear()
    for model_id, model in models.items():
        if not isinstance(model, dict):
            continue
        info = model.get("info")
        if isinstance(info, dict):
            info.setdefault("id", model_id)
        elif "info" not in model:
            model["info"] = {"id": model_id}
        info = model.get("info")
        if isinstance(info, dict) and info.get("id") == model_id:
            row = {**model, **info}
            row.pop("info", None)
            _persisted_catalog_rows.append(row)
    connections = connections or {
        1: {"enable": True, "api_type": "responses"},
    }
    max_index = max(connections, default=-1)
    base_urls = [f"https://provider-{index}.test/v1" for index in range(max_index + 1)]
    api_configs = {str(index): config for index, config in connections.items()}
    config = SimpleNamespace(
        OPENAI_API_BASE_URLS=base_urls,
        OPENAI_API_CONFIGS=api_configs,
    )
    return SimpleNamespace(
        state=SimpleNamespace(),
        app=SimpleNamespace(
            state=SimpleNamespace(MODELS=models, config=config),
        ),
    )


def _surface_request(*, model=None, **fields):
    """HTTP fixtures carry the same catalog context as the real application request."""
    request = _request({"flash-alias": {"urlIdx": 1, **(model or {"id": "flash-alias", "api_type": "responses"})}})
    for name, value in fields.items():
        setattr(request, name, value)
    return request


def _user():
    return SimpleNamespace(id="user-a", role="user")


def _model_context():
    return dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(user_id="user-a", chat={}),
        session=SimpleNamespace(
            id="agent-session-a",
            user_id="user-a",
            harness_session_id="dsh-a",
            model_id="flash-alias",
            context_state={},
        ),
    )


@pytest.mark.asyncio
async def test_initial_model_preference_save_keeps_the_event_loop_free_and_joins_before_ready(monkeypatch):
    import threading

    owner_thread = threading.get_ident()
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()
    saved = []
    context = _model_context()
    user = _user()
    request = _request({"flash-alias": {"id": "flash-alias", "api_type": "responses"}})

    async def target_rpc(_target, _method, payload, *, rpc_id):
        return {"selected": {**payload, "reasoningEffort": "high"}}

    def remember(given_user, model_id, effort):
        assert threading.get_ident() != owner_thread
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(2)
        saved.append((given_user, model_id, effort))

    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_args: {"flash-alias": {"id": "flash-alias"}})
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_remember_reasoning_effort", remember)
    selecting = asyncio.create_task(dsh_web._select_initial_context_model(None, request, user, context))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        assert not selecting.done()
        assert saved == []
    finally:
        release.set()
    selected = await selecting
    assert selected["reasoningEffort"] == "high"
    assert saved == [(user, "flash-alias", "high")]


def test_shared_dsh_resolution_never_falls_back_to_a_user_executor(monkeypatch):
    monkeypatch.setattr(
        dsh_web, "select_harness_worker", lambda *_args, **_kwargs: None
    )

    with pytest.raises(HTTPException) as raised:
        asyncio.run(dsh_web._resolve_target(SimpleNamespace(), _user()))

    assert raised.value.status_code == 503
    assert raised.value.detail == "WanglabAI shared DSH pool is not configured"


def test_initial_model_prefers_explicit_and_rejects_unknown_explicit_model():
    authorized = {"catalog-first": {}, "admin-default": {}, "requested": {}}
    request = _surface_request(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(DEFAULT_MODELS="missing, admin-default")
            )
        )
    )

    assert (
        dsh_web._initial_authorized_model_id(request, authorized, "requested")
        == "requested"
    )
    assert dsh_web._initial_authorized_model_id(request, authorized, "missing") == ""


def test_initial_model_uses_admin_default_without_an_explicit_model():
    authorized = {"catalog-first": {}, "admin-default": {}}
    request = _surface_request(
        app=SimpleNamespace(
            state=SimpleNamespace(
                config=SimpleNamespace(DEFAULT_MODELS="missing, admin-default")
            )
        )
    )

    assert dsh_web._initial_authorized_model_id(request, authorized) == "admin-default"


@pytest.mark.parametrize("requested_model", ["Deepseek v4 flash", "deepseek-flash"])
def test_initial_model_resolves_retained_alias_to_authorized_canonical_row(requested_model):
    request = _request(
        {
            "Deepseek v4 flash": {
                "name": "Deepseek flash",
                "info": {"base_model_id": "deepseek-flash", "is_active": True},
            },
            "deepseek-flash": {"name": "Deepseek flash"},
        },
        connections={1: {"enable": True, "api_type": "openai", "models": [
            {"id": "deepseek-flash", "provider_family": "deepseek"},
        ]}},
    )
    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["deepseek-flash"]
    assert dsh_web._initial_authorized_model_id(request, authorized, requested_model) == "deepseek-flash"
    context = _model_context()
    context.session.model_id = "Deepseek v4 flash"
    assert dsh_web._model_for_chat(request, _user(), context)[0] == "deepseek-flash"


@pytest.mark.parametrize("rejected", ["canonical-disabled", "canonical-forbidden", "alias-disabled", "alias-hidden"])
def test_initial_model_alias_cannot_bypass_model_availability(monkeypatch, rejected):
    request = _request(
        {
            "old-flash": {
                "info": {
                    "base_model_id": "deepseek-flash",
                    "is_active": rejected != "alias-disabled",
                    "meta": {"hidden": rejected == "alias-hidden"},
                },
            },
            "deepseek-flash": {"info": {"is_active": rejected != "canonical-disabled"}},
        },
        connections={1: {"enable": True, "api_type": "openai", "models": [
            {"id": "deepseek-flash", "provider_family": "deepseek"},
        ]}},
    )
    if rejected == "canonical-forbidden":
        monkeypatch.setattr(dsh_web, "get_filtered_models", lambda models, _user: [])
    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert dsh_web._initial_authorized_model_id(request, authorized, "old-flash") == ""


def test_initial_model_falls_back_to_catalog_order_without_admin_default():
    request = _surface_request(
        app=SimpleNamespace(
            state=SimpleNamespace(config=SimpleNamespace(DEFAULT_MODELS=None))
        )
    )

    assert (
        dsh_web._initial_authorized_model_id(
            request, {"catalog-first": {}, "catalog-second": {}}
        )
        == "catalog-first"
    )
    assert dsh_web._initial_authorized_model_id(request, {}) == ""


@pytest.mark.parametrize("saved_model", ["old-alias", "removed-model"])
def test_warm_draft_repairs_model_without_replacing_identity_or_choices(monkeypatch, saved_model):
    user = _user()
    route = "draft-" + "b" * 32
    state = {
        "model_id": saved_model, "protocol": "responses", "project_id": None,
        "workspace_folder_id": None, "workspace_root": "/home/user/workspace/owned",
        "harness_session_id": "native-owned", "agent_mode": "standard",
        "agent_preset": "standard", "initialized_model_id": saved_model,
    }
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, route): state})
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_: {
        "canonical": {"api_type": "responses", "_wangh_alias_ids": ["old-alias"]},
    })
    context = dsh_web._ephemeral_draft_context(
        user, route, SimpleNamespace(query_params={"model": "canonical"}),
    )
    assert context.session["model_id"] == "canonical"
    assert context.harness_session_id == "native-owned"
    assert context.workspace_root == "/home/user/workspace/owned"
    assert context.session["context_state"]["agent_mode"] == "standard"
    assert state["initialized_model_id"] == saved_model


def test_warm_draft_same_model_uses_cached_choice_without_catalog_lookup(monkeypatch):
    user = _user()
    route = "draft-" + "c" * 32
    state = {
        "model_id": "canonical", "protocol": "responses", "project_id": None,
        "workspace_folder_id": None, "workspace_root": "/home/user/workspace/owned",
        "harness_session_id": "native-owned", "agent_mode": "standard", "agent_preset": "standard",
        "native_harness_session_id": "native-owned", "initialized_model_id": "canonical",
    }
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, route): state})
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_: pytest.fail("Cached healthy model must skip catalog"))
    context = dsh_web._ephemeral_draft_context(user, route, SimpleNamespace(query_params={"model": "canonical"}))
    assert context.session["model_id"] == "canonical"
    assert context.harness_session_id == "native-owned"


def test_initial_selection_resolves_saved_model_alias(monkeypatch):
    context = _model_context()
    context.session.model_id = "old-alias"
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_: {
        "canonical": {"_wangh_alias_ids": ["old-alias"]},
    })
    calls = []

    async def rpc(_target, method, payload, *, rpc_id):
        calls.append((method, payload))
        return {"selected": {"provider": payload["provider"], "model": payload["model"]}}

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    selected = asyncio.run(dsh_web._select_initial_context_model(None, None, _user(), context))
    assert selected["model"] == "canonical"
    assert calls == [("session.selectModel", {
        "sessionId": "dsh-a", "provider": dsh_web.managed_dsh_provider_name("canonical"),
        "model": "canonical",
    })]


@pytest.mark.parametrize("model_parameter", ["model", "modelId"])
def test_warm_draft_catalog_lookup_keeps_initial_deadline_responsive(monkeypatch, model_parameter):
    import threading

    user = _user()
    route = "draft-" + "e" * 32
    state = {
        "model_id": "old-alias", "protocol": "responses", "project_id": None,
        "workspace_folder_id": None, "workspace_root": "/home/user/workspace/owned",
        "harness_session_id": "native-owned", "agent_mode": "standard",
        "agent_preset": "standard",
        "updated_at": dsh_web.time.time(),
    }
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, route): state})
    monkeypatch.setattr(dsh_web, "_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS", 0.05)
    release = threading.Event()

    async def exercise():
        loop = asyncio.get_running_loop()
        owner_thread = threading.get_ident()
        entered = asyncio.Event()

        def catalog(*_args):
            assert threading.get_ident() != owner_thread
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(2)
            return {"canonical": {"api_type": "responses", "_wangh_alias_ids": ["old-alias"]}}

        monkeypatch.setattr(dsh_web, "_authorized_model_catalog", catalog)
        request = _surface_request(query_params={model_parameter: "canonical"})
        task = asyncio.create_task(dsh_web.dsh_web_chat_proxy(request, route, "api/session/create", user))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            # A held synchronous catalog must not prevent the route deadline firing.
            with pytest.raises(HTTPException) as timeout:
                await task
            assert timeout.value.status_code == 503
            assert not release.is_set()
            assert state["harness_session_id"] == "native-owned"
            assert "native_harness_session_id" not in state
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(exercise())


@pytest.mark.parametrize("query", [{}, {"model": "flash-alias"}, {"modelId": "flash-alias"}])
def test_warm_draft_unchanged_model_keeps_existing_fast_path(monkeypatch, query):
    context = _model_context()
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(_user().id, context.chat_id): {"model_id": "flash-alias"}})
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_: context)

    async def unexpected_thread(*_args, **_kwargs):
        pytest.fail("Warm requests with unchanged model should not dispatch thread work")

    monkeypatch.setattr(dsh_web.asyncio, "to_thread", unexpected_thread)
    assert asyncio.run(dsh_web._resolve_scoped_surface_context(
        SimpleNamespace(query_params=query), _user(), context.chat_id,
    )) is context


@pytest.mark.parametrize("projection", [{}, {"values": {"agentPreset": "removed-mode"}}, {"values": None}])
def test_existing_draft_requires_authoritative_native_mode(monkeypatch, projection):
    context = _model_context()
    context.session.id = None
    draft = {"harness_session_id": context.harness_session_id}
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(_user().id, context.chat_id): draft})

    async def rpc(_target, method, payload, *, rpc_id):
        if method == "session.list":
            return {"items": [{"sessionId": context.harness_session_id,
                "projections": {"values": {"agentPreset": "minimal"}}}]}
        assert method == "session.projections"
        return projection

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    with pytest.raises(HTTPException) as unavailable:
        asyncio.run(dsh_web._recover_draft_create_mode(None, _user(), context))
    assert unavailable.value.status_code == 409
    assert draft == {"harness_session_id": context.harness_session_id}


@pytest.mark.parametrize("stage", ["session.list", "session.projections", "forward-create", "initial-model"])
def test_initial_draft_budget_covers_complete_recovery(monkeypatch, stage):
    context = _model_context()
    context.session.id = None
    user = _user()
    user.settings = {"wangh": {"agent_modes": {"capability_defaults": {"minimal": {"fetch": True}}}}}
    draft = {"harness_session_id": context.harness_session_id}
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(_user().id, context.chat_id): draft})
    monkeypatch.setattr(dsh_web, "_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS", 0.01)

    async def stalled(*_args, **_kwargs):
        await asyncio.Future()

    async def rpc(_target, method, payload, *, rpc_id):
        if method == stage:
            await stalled()
        if method == "session.list":
            return {"items": [{"sessionId": context.harness_session_id}]}
        return {"kind": "sequenced", "values": {"agentPreset": "standard"}}

    target = dsh_web.DshProxyTarget(
        base_url="http://dsh.test", headers={}, connection={}, policy_id="policy-a",
        context_id="default", direct=False,
    )

    async def ensure(*_args, **_kwargs):
        return target

    class Response:
        status = 200
        headers = {"content-type": "application/json"}

        async def read(self):
            return json.dumps({"rpcId": "bounded-create", "result": {
                "ok": True, "value": {"sessionId": context.harness_session_id},
            }}).encode()

        def release(self):
            pass

    class Proxy:
        async def request(self, *_args, **_kwargs):
            if stage == "forward-create":
                await stalled()
            return Response()

    async def proxy():
        return Proxy()

    monkeypatch.setattr(dsh_web, "_ensure_model_catalog", ensure)
    monkeypatch.setattr(dsh_web, "_resolve_target", ensure)
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    monkeypatch.setattr(dsh_web, "_get_proxy_session", proxy)
    monkeypatch.setattr(dsh_web, "_select_initial_context_model", stalled)
    body = json.dumps({"type": "client-request", "rpcId": "bounded-create",
        "method": "session/create", "payload": {"args": {"request": {}}}}).encode()
    request = _surface_request(method="POST", headers={}, url=SimpleNamespace(query=""),
        body=lambda: asyncio.sleep(0, result=body))
    with pytest.raises(HTTPException) as timeout:
        asyncio.run(dsh_web._proxy_http(request, "api/session/create", user, context=context))
    assert timeout.value.status_code == 503
    assert "native_harness_session_id" not in draft
    assert context.harness_session_id == "dsh-a"


def test_initialized_draft_and_stream_are_outside_bootstrap_budget(monkeypatch):
    context = _model_context()
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(_user().id, context.chat_id): {
        "native_harness_session_id": context.harness_session_id,
    }})
    monkeypatch.setattr(dsh_web, "_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS", 0.001)

    async def settled(*_args, **_kwargs):
        await asyncio.sleep(0.005)
        return "stream response"

    monkeypatch.setattr(dsh_web, "_proxy_http_impl", settled)
    for path in ("api/session/create", "api/session/follow"):
        assert asyncio.run(dsh_web._proxy_http(None, path, _user(), context=context)) == "stream response"


@pytest.mark.parametrize("path", ["api/session/create", "api/session.create"])
@pytest.mark.parametrize("cancel_request", [False, True])
def test_initial_draft_budget_includes_owner_lock_queue(monkeypatch, path, cancel_request):
    context = replace(_model_context(), chat_id="draft-" + "d" * 32)
    context.session.id = None
    key = (_user().id, context.chat_id)
    monkeypatch.setattr(dsh_web, "_draft_contexts", {key: {
        "harness_session_id": context.harness_session_id,
    }})
    monkeypatch.setattr(dsh_web, "_draft_materialization_locks", {})
    monkeypatch.setattr(dsh_web, "_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS", 0.01)

    async def resolve(*_args):
        return context

    async def proxy(*_args, **_kwargs):
        pytest.fail("A queued create must not reach the upstream")

    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    monkeypatch.setattr(dsh_web, "_proxy_http", proxy)

    async def exercise():
        lock = asyncio.Lock()
        await lock.acquire()
        dsh_web._draft_materialization_locks[key] = lock
        try:
            if cancel_request:
                task = asyncio.create_task(dsh_web.dsh_web_chat_proxy(None, context.chat_id, path, _user()))
                await asyncio.sleep(0)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(HTTPException) as timeout:
                    await dsh_web.dsh_web_chat_proxy(None, context.chat_id, path, _user())
                assert timeout.value.status_code == 503
            assert lock.locked()
            assert not lock._waiters
        finally:
            lock.release()

    asyncio.run(exercise())


@pytest.mark.parametrize("path", ["api/session/create", "api/session.create"])
def test_initial_draft_caller_cancellation_propagates(monkeypatch, path):
    context = _model_context()
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(_user().id, context.chat_id): {
        "harness_session_id": context.harness_session_id,
    }})

    async def exercise():
        entered = asyncio.Event()
        cancelled = asyncio.Event()

        async def pending(*_args, **_kwargs):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        monkeypatch.setattr(dsh_web, "_proxy_http_impl", pending)
        task = asyncio.create_task(dsh_web._proxy_http(None, path, _user(), context=context))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelled.is_set()

    asyncio.run(exercise())


@pytest.mark.parametrize("outcome", ["existing", "new", "missing-old", "projection-error", "projection-timeout", "create-timeout", "foreign-create"])
def test_scoped_create_restores_existing_identity_and_only_creates_new_drafts(monkeypatch, outcome):
    context = _model_context()
    if outcome != "missing-old":
        context.session.id = None
    user = _user()
    user.settings = {}
    draft = {"harness_session_id": context.harness_session_id}
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, context.chat_id): draft} if outcome != "missing-old" else {})
    monkeypatch.setattr(dsh_web, "_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS", 0.02)
    target = dsh_web.DshProxyTarget(base_url="http://dsh.test", headers={}, connection={},
        policy_id="policy-a", context_id="default", direct=False)
    queried, selected = [], []

    async def ensure(*_args, **_kwargs):
        return target

    async def rpc(_target, method, payload, *, rpc_id):
        queried.append((method, payload))
        if method == "session.projections":
            if outcome == "projection-timeout":
                await asyncio.Future()
            if outcome == "existing":
                return {"kind": "sequenced", "values": {"agentPreset": "standard"}}
            raise dsh_web.HarnessRpcError(method, {"code": "gateway/internal" if outcome == "projection-error" else "session/not-found", "message": "unavailable", "details": {}})
        assert method == "session.create"
        if outcome == "create-timeout":
            await asyncio.Future()
        return {"sessionId": "different-id" if outcome == "foreign-create" else context.harness_session_id, "agentPreset": "minimal"}

    async def select(*_args):
        selected.append(True)

    monkeypatch.setattr(dsh_web, "_ensure_model_catalog", ensure)
    monkeypatch.setattr(dsh_web, "_resolve_target", ensure)
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    monkeypatch.setattr(dsh_web, "_select_initial_context_model", select)
    body = json.dumps({"type": "client-request", "rpcId": "scoped-create", "method": "session/create",
        "payload": {"args": {"request": {"agentPreset": "minimal"}}}}).encode()
    request = _surface_request(method="POST", headers={}, url=SimpleNamespace(query=""),
        body=lambda: asyncio.sleep(0, result=body))
    if outcome.endswith("timeout"):
        with pytest.raises(HTTPException) as timeout:
            asyncio.run(dsh_web._proxy_http(request, "api/session/create", user, context=context))
        assert timeout.value.status_code == 503
    else:
        response = asyncio.run(dsh_web._proxy_http(request, "api/session/create", user, context=context))
        result = json.loads(response.body)["result"]
        assert result["ok"] is (outcome in {"existing", "new"})
        if result["ok"]:
            assert result["value"]["sessionId"] == context.harness_session_id
    creates = [payload for method, payload in queried if method == "session.create"]
    assert len(creates) == (1 if outcome in {"new", "create-timeout", "foreign-create"} else 0)
    assert selected == ([True] if outcome in {"existing", "new"} else [])
    assert ("native_harness_session_id" in draft) is (outcome in {"existing", "new"})


def test_opening_draft_keeps_agent_tables_untouched(monkeypatch):
    draft_id = "draft-" + "1" * 32
    request = _request(
        {
            "flash-alias": {
                "id": "flash-alias",
                "name": "Flash",
                "api_type": "responses",
            }
        }
    )
    request.query_params = {"model": "flash-alias"}
    dsh_web._draft_contexts.clear()
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda _chat_id, _user_id: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda _chat_id: None)
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_draft_session_by_route_id",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_or_create_workspace",
        lambda **_kwargs: pytest.fail("opening a draft must not create a workspace"),
    )
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_or_create_session",
        lambda **_kwargs: pytest.fail("opening a draft must not create a session"),
    )
    monkeypatch.setattr(
        dsh_web,
        "_authorized_model_catalog",
        lambda *_args: request.app.state.MODELS,
    )
    monkeypatch.setattr(
        dsh_web,
        "_default_agent_mode",
        lambda _user: ("minimal", {"base": "minimal"}),
    )

    context = dsh_web._resolve_chat_context(_user(), draft_id, request)
    recovered = dsh_web._resolve_chat_context(_user(), draft_id)

    assert context.harness_session_id != draft_id
    assert context.session["id"] is None
    assert recovered.harness_session_id == context.harness_session_id
    assert recovered.session["model_id"] == "flash-alias"

    other_user = SimpleNamespace(**{**vars(_user()), "id": "other-owner"})
    other = dsh_web._resolve_chat_context(other_user, draft_id, request)
    assert other.harness_session_id != context.harness_session_id
    rejected = dsh_web._validate_scoped_rpc_envelope(other, {
        "type": "client-request", "rpcId": "foreign-draft",
        "method": "session.history",
        "payload": {"sessionId": context.harness_session_id},
    }, other_user)
    assert json.loads(rejected.body)["result"]["error"]["code"] == "session-not-found"
    dsh_web._draft_contexts.clear()


def test_saved_draft_route_rejects_another_owner_before_creating_a_draft(monkeypatch):
    draft_id = "draft-" + "a" * 32
    monkeypatch.setattr(dsh_web, "_draft_contexts", {})
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda *_args: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda _chat_id: "other-owner")
    monkeypatch.setattr(dsh_web, "_ephemeral_draft_context", lambda *_args: pytest.fail("a foreign saved route must not become a draft"))

    with pytest.raises(HTTPException) as error:
        dsh_web._resolve_chat_context(_user(), draft_id, _request({}))

    assert error.value.status_code == 404


def test_opening_draft_rejects_an_unknown_explicit_model(monkeypatch):
    draft_id = "draft-" + "2" * 32
    request = _request({"available": {"id": "available", "api_type": "responses"}})
    request.query_params = {"model": "missing"}
    dsh_web._draft_contexts.clear()
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda _chat_id, _user_id: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda _chat_id: None)
    monkeypatch.setattr(
        dsh_web.Agents, "get_draft_session_by_route_id", lambda *_args: None
    )
    monkeypatch.setattr(
        dsh_web, "_authorized_model_catalog", lambda *_args: request.app.state.MODELS
    )

    with pytest.raises(HTTPException) as error:
        dsh_web._resolve_chat_context(_user(), draft_id, request)

    assert error.value.status_code == 404
    assert error.value.detail == "WanglabAI chat model not found"


def test_chat_context_uses_one_terminal_and_an_opaque_chat_workspace():
    context = _model_context()
    context.session.context_state = {
        "project": {"terminal_context_id": "must-not-create-another-terminal"}
    }

    assert context.terminal_context_id == "default"
    assert context.workspace_root == (
        "/home/user/workspace/.wangh/chats/" f"{dsh_web.workspace_key('user-a:chat-a')}"
    )


def test_chat_context_rejects_unmarked_openwebui_chat(monkeypatch):
    chat = SimpleNamespace(
        id="chat-a",
        user_id="user-a",
        project_id=None,
        chat={
            "models": ["flash-alias"],
            "history": {
                "messages": {"m": {"role": "user", "content": "keep"}},
                "currentId": "m",
            },
        },
    )
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda _chat_id, _user_id: chat)
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_session_by_chat",
        lambda *_args: pytest.fail("unmarked chats must not query DSH sessions"),
    )
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_or_create_session",
        lambda **_kwargs: pytest.fail("unmarked chats must not create DSH sessions"),
    )

    with pytest.raises(HTTPException) as error:
        dsh_web._resolve_chat_context(_user(), "chat-a", SimpleNamespace())

    assert error.value.status_code == 409


def test_marked_historical_chat_initializes_its_missing_session(monkeypatch):
    chat = SimpleNamespace(
        id="chat-a",
        user_id="user-a",
        project_id=None,
        chat={
            "models": ["Deepseek v4 flash"],
            "agentPreset": "minimal",
            "wangh_surface": "dsh",
            "history": {
                "messages": {"m": {"role": "user", "content": "keep"}},
                "currentId": "m",
            },
        },
    )
    model = {
        "id": "Deepseek v4 flash",
        "urlIdx": 7,
        "api_type": "openai",
        "catalogModelId": "deepseek-v4-flash",
    }
    session = SimpleNamespace(
        id="session-a",
        user_id="user-a",
        chat_id="chat-a",
        harness_session_id="chat-a",
        project_id=None,
    )
    created = []
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda _chat_id, _user_id: chat)
    monkeypatch.setattr(dsh_web.Agents, "get_session_by_chat", lambda *_args: None)
    monkeypatch.setattr(
        dsh_web, "_authorized_model_catalog", lambda *_args: {model["id"]: model}
    )
    monkeypatch.setattr(
        dsh_web, "_agent_mode", lambda *_args: ("minimal", {"base": "minimal"})
    )
    monkeypatch.setattr(
        dsh_web.Agents,
        "get_or_create_workspace",
        lambda **_kwargs: SimpleNamespace(id="workspace-a"),
    )

    def create_session(**values):
        created.append(values)
        return session

    monkeypatch.setattr(dsh_web.Agents, "get_or_create_session", create_session)

    context = dsh_web._resolve_chat_context(_user(), "chat-a", SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())))

    assert context.session is session
    assert created == [
        {
            "user_id": "user-a",
            "chat_id": "chat-a",
            "harness_session_id": "chat-a",
            "model_id": "Deepseek v4 flash",
            "protocol": "openai-completions",
            "workspace_id": "workspace-a",
            "project_id": None,
            "harness_worker_url": None,
            "agent_preset": "minimal",
            "agent_mode": "minimal",
        }
    ]


@pytest.mark.parametrize("catalog,defaults,expected", [
    # Another alias of the same native model keeps the conversation on it.
    ({"Flash": {"id": "Flash", "urlIdx": 7, "api_type": "openai", "catalogModelId": "retired-native"},
      "Pro": {"id": "Pro", "urlIdx": 7, "api_type": "openai", "catalogModelId": "pro"}}, "", "Flash"),
    # Otherwise the next valid default, skipping a removed default.
    ({"Flash": {"id": "Flash", "urlIdx": 7, "api_type": "openai", "catalogModelId": "flash"},
      "Pro": {"id": "Pro", "urlIdx": 7, "api_type": "openai", "catalogModelId": "pro"}}, "Gone,Pro", "Pro"),
])
def test_historical_chat_of_a_removed_model_opens_on_a_valid_model(monkeypatch, catalog, defaults, expected):
    history = {"messages": {"m": {"role": "assistant", "model": "retired-native", "content": "keep"}}, "currentId": "m"}
    chat = SimpleNamespace(id="chat-a", user_id="user-a", project_id=None, chat={
        "models": ["retired-native"], "agentPreset": "minimal", "wangh_surface": "dsh", "history": history,
    })
    created = []
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda _chat_id, _user_id: chat)
    monkeypatch.setattr(dsh_web.Agents, "get_session_by_chat", lambda *_args: None)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_args: catalog)
    monkeypatch.setattr(dsh_web, "_agent_mode", lambda *_args: ("minimal", {"base": "minimal"}))
    monkeypatch.setattr(dsh_web.Agents, "get_or_create_workspace", lambda **_kwargs: SimpleNamespace(id="workspace-a"))
    monkeypatch.setattr(dsh_web.Agents, "get_or_create_session",
                        lambda **values: created.append(values) or SimpleNamespace(
                            id="session-a", user_id="user-a", chat_id="chat-a", harness_session_id="chat-a", project_id=None))
    request = _surface_request(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(DEFAULT_MODELS=defaults))))

    dsh_web._resolve_chat_context(_user(), "chat-a", request)

    assert [values["model_id"] for values in created] == [expected]
    assert chat.chat["models"] == ["retired-native"] and chat.chat["history"] == history


def test_project_context_reuses_terminal_and_shares_project_workspace():
    context = _model_context()
    context.session.project_id = 42
    context.session.context_state = {"project": {"terminal_context_id": "project-42"}}

    assert context.terminal_context_id == "default"
    assert context.workspace_root == "/home/user/workspace/.projects/42"


@pytest.mark.parametrize("saved_defaults", [False, True])
def test_workspace_bind_uses_owned_project_and_deterministic_session(
    monkeypatch, _workspace_project, saved_defaults
):
    context = _model_context()
    context.session.project_id = None
    next_id = dsh_web._workspace_harness_session_id("user-a", "chat-a", 42, "dsh-a")
    rebound = _model_context()
    rebound.session.project_id = 42
    rebound.session.harness_session_id = next_id
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"projectId": 42}))
    calls = []
    rpc_calls = []
    user = _user()
    if saved_defaults:
        user.settings = {"wangh": {"agent_modes": {"capability_defaults": {"minimal": {"fetch": True}}}}}

    monkeypatch.setattr(
        dsh_web,
        "_resolve_chat_context",
        lambda *_args, **_kwargs: rebound if calls else context,
    )

    def bind(chat_id, **values):
        calls.append((chat_id, values))

    monkeypatch.setattr(dsh_web.Agents, "bind_empty_chat_workspace", bind)

    async def resolve_target(*_args, **_kwargs):
        return SimpleNamespace()

    async def target_rpc(_target, method, payload, *, rpc_id):
        rpc_calls.append((method, payload, rpc_id))
        if method == "session.create":
            return {"sessionId": payload["sessionId"]}
        if method == "tool.list":
            return {"tools": [
                {"name": "read", "required": True, "enabled": True},
                {"name": "web_search", "required": False, "enabled": False},
            ]}
        return {}

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": getattr(value.session, "project_id", None),
            "root": value.workspace_root,
            "chatId": value.chat_id,
            "sessionId": value.harness_session_id,
            "chatPath": f"/c/{value.chat_id}",
            "locked": False,
            "projects": [],
        },
    )

    result = asyncio.run(dsh_web.bind_dsh_chat_workspace(request, "chat-a", user))

    assert result["projectId"] == 42
    assert result["reload"] is False
    assert result["chatId"] == "chat-a"
    assert result["sessionId"] == next_id
    assert result["chatPath"] == "/c/chat-a"
    assert calls == [
        (
            "chat-a",
            {
                "user_id": "user-a",
                "project_id": 42,
                "folder_id": "folder-project",
                "harness_session_id": next_id,
                "expected_harness_session_id": "dsh-a",
                "workspace_root": "/home/user/workspace/.projects/42",
            },
        )
    ]
    assert [(method, payload) for method, payload, _rpc_id in rpc_calls] == [
        (
            "session.create",
            {
                "sessionId": next_id,
                "cwd": rebound.workspace_root,
                "agentPreset": "minimal",
                "permissionPreset": "workspace-write",
                "webToolDefaults": {"fetch": True},
            },
        ),
        *([
            ("tool.list", {"sessionId": next_id}),
            ("tool.select", {"sessionId": next_id, "tools": ["read", "web_search"], "subagentsEnabled": False,
                "webToolOverrides": {"fetch": True}}),
        ] if saved_defaults else []),
        ("workspace.archiveSession", {"sessionId": "dsh-a"}),
    ]


def test_draft_workspace_bind_defers_native_session_creation(
    monkeypatch, _workspace_project
):
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args: False)
    draft_id = "draft-" + "d" * 32
    context = _model_context()
    context = dsh_web.DshChatContext(
        chat_id=draft_id,
        chat=context.chat,
        session=context.session,
    )
    next_id = dsh_web._workspace_harness_session_id("user-a", draft_id, 42, "dsh-a")
    rebound = dsh_web.DshChatContext(
        chat_id=draft_id,
        chat=context.chat,
        session=SimpleNamespace(
            **{
                **vars(context.session),
                "harness_session_id": next_id,
                "project_id": 42,
            }
        ),
    )
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"projectId": 42}))
    calls = []
    rpc_calls = []
    monkeypatch.setattr(
        dsh_web,
        "_resolve_chat_context",
        lambda *_args, **_kwargs: rebound if calls else context,
    )

    def bind(harness_session_id, **values):
        calls.append((harness_session_id, values))
        return rebound.session

    monkeypatch.setattr(dsh_web.Agents, "bind_draft_session_to_project", bind)
    def update_context(_session_id, *, state, **_kwargs):
        rebound.session.context_state = state
        return rebound.session
    monkeypatch.setattr(dsh_web.Agents, "update_context", update_context)

    async def resolve_target(*_args, **_kwargs):
        return SimpleNamespace()

    async def target_rpc(_target, method, payload, *, rpc_id):
        rpc_calls.append((method, payload, rpc_id))
        if method == "session.projections":
            return {"asOfSeq": 3, "values": {"permissions": {"currentValue": "read-only"}}}
        return {"sessionId": payload["sessionId"]} if method == "session.create" else {}

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": value.session.project_id,
            "root": value.workspace_root,
            "chatId": value.chat_id,
            "sessionId": value.harness_session_id,
            "chatPath": "/",
            "locked": False,
            "projects": [],
        },
    )

    result = asyncio.run(dsh_web.bind_dsh_chat_workspace(request, draft_id, _user()))

    assert result["sessionId"] == next_id
    assert result["modelDirectoryCacheKey"] == "existing-owner-key"
    assert result["modelDirectoryRevision"] == "existing-authorized-revision"
    assert result["reload"] is False
    assert calls == [
        (
            "dsh-a",
            {
                "user_id": "user-a",
                "project_id": 42,
                "folder_id": "folder-project",
                "draft_route_id": draft_id,
                "next_harness_session_id": next_id,
                "workspace_root": "/home/user/workspace/.projects/42",
            },
        )
    ]
    # The draft route only commits the binding. The resident DSH runtime owns
    # the single session.create after it receives the new target; the old
    # session is cleaned up asynchronously.
    assert [(method, payload) for method, payload, _rpc_id in rpc_calls] == [
        ("session.projections", {"sessionId": "dsh-a"}),
        ("workspace.archiveSession", {"sessionId": "dsh-a"}),
    ]


def test_ephemeral_draft_workspace_bind_stays_on_hero(monkeypatch, _workspace_project):
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args: False)
    draft_id = "draft-" + "e" * 32
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"projectId": 42}))
    monkeypatch.setattr(
        dsh_web,
        "_draft_contexts",
        {
            (_user().id, draft_id): {
                "model_id": "flash-alias",
                "protocol": "responses",
                "project_id": None,
                "workspace_folder_id": None,
                "workspace_root": dsh_web.conversation_workspace_path(
                    None, "user-a", draft_id
                ),
                "harness_session_id": draft_id,
                "agent_mode": "minimal",
                "agent_preset": "minimal",
            }
        },
    )
    calls = []
    test_user = _user()

    monkeypatch.setattr(
        dsh_web,
        "_resolve_target",
        lambda *_args, **_kwargs: pytest.fail(
            "a browser draft must let the resident runtime create the target"
        ),
    )
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": value.session["project_id"],
            "root": value.workspace_root,
            "chatId": value.chat_id,
            "sessionId": value.harness_session_id,
            "chatPath": "/",
            "locked": False,
            "projects": [],
            "folders": [],
        },
    )
    monkeypatch.setattr(
        dsh_web,
        "_resolve_chat_context",
        lambda _given_user, _chat_id, _request=None: (
            calls.append(_request)
            or dsh_web._ephemeral_draft_context(test_user, draft_id, request)
        ),
    )
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})

    result = asyncio.run(dsh_web.bind_dsh_chat_workspace(request, draft_id, test_user))

    assert result["projectId"] == 42
    assert result["chatPath"] == "/"
    assert result["sessionId"] != draft_id
    assert calls


def test_persisted_blank_draft_folder_binding_keeps_native_root_and_settings(monkeypatch, _workspace_project):
    draft_id = "draft-" + "a" * 32
    base = _model_context()
    context = dsh_web.DshChatContext(draft_id, base.chat, base.session)
    context.session.chat_id = None
    context.session.context_version = 7
    context.session.context_state = {
        "workspace_root": "/home/user/workspace/.wangh/chats/original",
        "agent_mode": "standard", "agent_preset": "standard",
        "private_history": {"messages": ["keep"]},
        "workspace_initialization": {"session_id": "dsh-a", "values": {"permissions": {"currentValue": "read-only"}}},
    }
    original = dict(context.session.context_state)
    calls = []
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_a, **_k: context)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda *_a: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_a: None)
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_a: False)
    monkeypatch.setattr(dsh_web, "_resolve_target", lambda *_a, **_k: pytest.fail("filing must not replace native state"))
    monkeypatch.setattr(dsh_web, "_draft_materialization_locks", {})
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})

    def bind(session_id, **values):
        calls.append((session_id, values))
        context.session.project_id = values["project_id"]
        context.session.context_state = {**context.session.context_state,
            "workspace_folder_id": values["folder_id"], "workspace_folder_selected": True}
        return context.session

    monkeypatch.setattr(dsh_web.Agents, "bind_draft_session_to_project", bind)
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"folderId": "folder-project"}))
    result = asyncio.run(dsh_web.bind_dsh_chat_workspace(request, draft_id, _user()))
    assert result["sessionId"] == "dsh-a"
    assert result["root"] == original["workspace_root"]
    assert result["folderId"] == "folder-project" and result["chatPath"] == "/"
    assert calls == [("dsh-a", {
        "user_id": "user-a", "project_id": 42, "folder_id": "folder-project",
        "draft_route_id": draft_id, "next_harness_session_id": "dsh-a",
        "workspace_root": original["workspace_root"], "workspace_folder_selected": True,
        "expected_context_version": 7,
    })]
    assert all(context.session.context_state[key] == value for key, value in original.items())


def test_workspace_create_failure_does_not_change_database_binding(
    monkeypatch, _workspace_project
):
    context = _model_context()
    context.session.project_id = None
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"projectId": 42}))
    binds = []

    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_args: context)
    monkeypatch.setattr(
        dsh_web.Agents,
        "bind_empty_chat_workspace",
        lambda *args, **kwargs: binds.append((args, kwargs)),
    )

    async def resolve_target(*_args, **_kwargs):
        return SimpleNamespace()

    async def target_rpc(_target, method, _payload, *, rpc_id):
        assert method == "session.create"
        raise RuntimeError("worker unavailable")

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})

    with pytest.raises(HTTPException) as raised:
        asyncio.run(dsh_web.bind_dsh_chat_workspace(request, "chat-a", _user()))

    assert raised.value.status_code == 503
    assert binds == []


def test_new_workspace_failure_discards_the_unbound_project(
    monkeypatch, _workspace_project
):
    context = _model_context()
    context.session.project_id = None
    request = _surface_request(
        json=lambda: asyncio.sleep(0, result={"create": {"name": "Research"}})
    )
    events = []

    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_args: context)
    monkeypatch.setattr(
        dsh_web.Projects,
        "create_project",
        lambda user_id, form: (
            events.append(("create", user_id, form.name)) or SimpleNamespace(id=77)
        ),
    )
    monkeypatch.setattr(
        dsh_web.Projects,
        "delete_project_by_id",
        lambda project_id, user_id: events.append(("delete", project_id, user_id))
        or True,
    )

    async def resolve_target(*_args, **_kwargs):
        return SimpleNamespace()

    async def target_rpc(_target, method, payload, *, rpc_id):
        events.append((method, payload["sessionId"]))
        raise RuntimeError("worker unavailable")

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})

    with pytest.raises(HTTPException) as raised:
        asyncio.run(dsh_web.bind_dsh_chat_workspace(request, "chat-a", _user()))

    assert raised.value.status_code == 503
    assert events == [
        ("create", "user-a", "Research"),
        (
            "session.create",
            dsh_web._workspace_harness_session_id("user-a", "chat-a", 77, "dsh-a"),
        ),
        ("delete", 77, "user-a"),
    ]


def test_workspace_database_failure_archives_unpublished_session(
    monkeypatch, _workspace_project
):
    context = _model_context()
    context.session.project_id = None
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"projectId": 42}))
    next_id = dsh_web._workspace_harness_session_id("user-a", "chat-a", 42, "dsh-a")
    rpc_calls = []

    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_args: context)

    def bind(*_args, **_kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(dsh_web.Agents, "bind_empty_chat_workspace", bind)

    async def resolve_target(*_args, **_kwargs):
        return SimpleNamespace()

    async def target_rpc(_target, method, payload, *, rpc_id):
        rpc_calls.append((method, payload))
        return {"sessionId": payload["sessionId"]} if method == "session.create" else {}

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})

    with pytest.raises(HTTPException) as raised:
        asyncio.run(dsh_web.bind_dsh_chat_workspace(request, "chat-a", _user()))

    assert raised.value.status_code == 503
    assert raised.value.detail == "WanglabAI could not save the selected workspace"
    assert rpc_calls == [
        (
            "session.create",
            {
                "sessionId": next_id,
                "cwd": "/home/user/workspace/.projects/42",
                "agentPreset": "minimal",
                "permissionPreset": "workspace-write",
                "webToolDefaults": {"fetch": True},
            },
        ),
        ("workspace.archiveSession", {"sessionId": next_id}),
    ]


def test_workspace_old_archive_failure_does_not_delay_committed_switch(
    monkeypatch, _workspace_project
):
    context = _model_context()
    context.session.project_id = None
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"projectId": 42}))
    next_id = dsh_web._workspace_harness_session_id("user-a", "chat-a", 42, "dsh-a")
    binds = []
    rpc_calls = []

    rebound = _model_context()
    rebound.session.project_id = 42
    rebound.session.harness_session_id = next_id
    monkeypatch.setattr(
        dsh_web,
        "_resolve_chat_context",
        lambda *_args, **_kwargs: rebound if binds else context,
    )

    def bind(chat_id, **values):
        binds.append((chat_id, values))
        return context.session

    monkeypatch.setattr(dsh_web.Agents, "bind_empty_chat_workspace", bind)

    async def resolve_target(*_args, **_kwargs):
        return SimpleNamespace()

    async def target_rpc(_target, method, payload, *, rpc_id):
        rpc_calls.append((method, payload))
        if method == "session.create":
            return {"sessionId": payload["sessionId"]}
        if payload["sessionId"] == "dsh-a":
            raise RuntimeError("archive failed")
        return {}

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": value.session.project_id,
            "root": value.workspace_root,
            "chatId": value.chat_id,
            "sessionId": value.harness_session_id,
            "chatPath": f"/c/{value.chat_id}",
            "locked": False,
            "projects": [],
            "folders": [],
        },
    )

    result = asyncio.run(dsh_web.bind_dsh_chat_workspace(request, "chat-a", _user()))

    assert result["sessionId"] == next_id
    assert binds == [
        (
            "chat-a",
            {
                "user_id": "user-a",
                "project_id": 42,
                "folder_id": "folder-project",
                "harness_session_id": next_id,
                "expected_harness_session_id": "dsh-a",
                "workspace_root": "/home/user/workspace/.projects/42",
            },
        )
    ]
    assert rpc_calls == [
        (
            "session.create",
            {
                "sessionId": next_id,
                "cwd": "/home/user/workspace/.projects/42",
                "agentPreset": "minimal",
                "permissionPreset": "workspace-write",
                "webToolDefaults": {"fetch": True},
            },
        ),
        ("workspace.archiveSession", {"sessionId": "dsh-a"}),
    ]


def test_same_directory_group_change_skips_all_dsh_rpc(monkeypatch, _workspace_project):
    context = _model_context()
    context.session.project_id = 42
    context.session.chat_id = "chat-a"
    context.chat.folder_id = "folder-project"
    child = SimpleNamespace(
        id="folder-child",
        name="API",
        parent_id="folder-project",
        meta={
            "workspace_root": "/home/user/workspace/.projects/42",
            "workspace_project_id": 42,
        },
    )
    root = SimpleNamespace(
        id="folder-project",
        name="Research",
        parent_id=None,
        meta={dsh_web._WANGH_PROJECT_FOLDER_KEY: 42},
    )
    request = _surface_request(
        json=lambda: asyncio.sleep(
            0, result={"projectId": 42, "folderId": "folder-child"}
        )
    )
    binds = []
    rebound = dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(folder_id="folder-child"),
        session=context.session,
    )
    monkeypatch.setattr(
        dsh_web,
        "_resolve_chat_context",
        lambda *_args, **_kwargs: rebound if binds else context,
    )
    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folders_by_user_id",
        lambda _user_id: [root, child],
    )

    def bind(chat_id, **values):
        binds.append((chat_id, values))
        return context.session

    monkeypatch.setattr(dsh_web.Agents, "bind_empty_chat_workspace", bind)

    monkeypatch.setattr(
        dsh_web,
        "_resolve_target",
        lambda *_args, **_kwargs: pytest.fail("subspace switch must not resolve DSH"),
    )
    monkeypatch.setattr(
        dsh_web,
        "_target_rpc",
        lambda *_args, **_kwargs: pytest.fail("subspace switch must not call DSH"),
    )
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": 42,
            "folderId": value.chat.folder_id,
            "root": value.workspace_root,
            "chatId": value.chat_id,
            "sessionId": value.harness_session_id,
            "chatPath": "/c/chat-a",
            "locked": False,
            "projects": [],
            "folders": [],
        },
    )

    result = asyncio.run(dsh_web.bind_dsh_chat_workspace(request, "chat-a", _user()))

    assert result["sessionId"] == "dsh-a"
    assert result["folderId"] == "folder-child"
    assert result["modelDirectoryCacheKey"] == "existing-owner-key"
    assert result["modelDirectoryRevision"] == "existing-authorized-revision"
    assert binds == [
        (
            "chat-a",
            {
                "user_id": "user-a",
                "project_id": 42,
                "folder_id": "folder-child",
                "harness_session_id": "dsh-a",
                "expected_harness_session_id": "dsh-a",
                "workspace_root": "/home/user/workspace/.projects/42",
            },
        )
    ]


def test_create_native_child_folder_passes_parent_to_folder_table(monkeypatch):
    monkeypatch.setattr(dsh_web, "_embedded_model_directory_scope", lambda *_args: {
        "cache_key": "existing-owner-key", "cache_revision": "existing-authorized-revision",
    })
    context = _model_context()
    context.session.project_id = None
    context.session.chat_id = "chat-a"
    context.chat.folder_id = None
    parent = SimpleNamespace(id="folder-parent", name="Parent", parent_id=None, meta={})
    child = SimpleNamespace(
        id="folder-child", name="Child", parent_id=parent.id, meta={}
    )
    next_root = "/home/user/workspace/.folders/folder-parent/Child"
    folders = [parent]
    inserted = []
    bound = []
    request = _surface_request(
        json=lambda: asyncio.sleep(
            0,
            result={"createFolder": {"name": "Child", "parentId": parent.id}},
        )
    )
    rebound = dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(folder_id=child.id),
        session=context.session,
    )

    monkeypatch.setattr(
        dsh_web,
        "_resolve_chat_context",
        lambda *_args, **_kwargs: rebound if bound else context,
    )
    monkeypatch.setattr(
        dsh_web.Folders,
        "get_folder_by_id_and_user_id",
        lambda folder_id, user_id: (
            parent if (folder_id, user_id) == (parent.id, "user-a") else None
        ),
    )
    monkeypatch.setattr(
        dsh_web.Folders, "get_folders_by_user_id", lambda _user_id: folders
    )

    def insert(user_id, form, parent_id=None):
        inserted.append((user_id, form.name, parent_id))
        folders.append(child)
        return child

    monkeypatch.setattr(dsh_web.Folders, "insert_new_folder", insert)

    def bind(chat_id, **values):
        bound.append((chat_id, values))
        context.session.context_state = {"workspace_root": values["workspace_root"]}
        context.session.harness_session_id = values["harness_session_id"]

    monkeypatch.setattr(dsh_web.Agents, "bind_empty_chat_workspace", bind)
    rpc_calls = []

    async def resolve(*_args, **_kwargs):
        return SimpleNamespace()

    async def rpc(_target, method, payload, **_kwargs):
        rpc_calls.append((method, payload))
        return {"sessionId": payload["sessionId"]} if method == "session.create" else {}

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve)
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": None,
            "folderId": value.chat.folder_id,
            "root": value.workspace_root,
            "chatId": value.chat_id,
            "sessionId": value.harness_session_id,
            "chatPath": "/c/chat-a",
            "locked": False,
            "folders": [],
        },
    )

    result = asyncio.run(dsh_web.bind_dsh_chat_workspace(request, "chat-a", _user()))

    assert inserted == [("user-a", "Child", "folder-parent")]
    assert result["folderId"] == "folder-child"
    assert result["root"] == next_root
    assert bound[0][1]["workspace_root"] == next_root
    assert rpc_calls[0] == (
        "session.create",
        {
            "sessionId": result["sessionId"],
            "cwd": next_root,
            "agentPreset": "minimal",
            "permissionPreset": "workspace-write",
            "webToolDefaults": {"fetch": True},
        },
    )


@pytest.mark.parametrize("previous_result", ["busy", "accepted", "rejected", "failed_before_admission"])
def test_prompt_admission_conflict_happens_before_draft_materialization(monkeypatch, previous_result):
    context = _model_context()
    context = dsh_web.DshChatContext(
        chat_id="draft-" + "f" * 32,
        chat=context.chat,
        session=context.session,
    )
    materialized = []
    request = _surface_request(
        app=SimpleNamespace(state=SimpleNamespace(local_agent_dispatcher=object()))
    )
    envelope = {
        "type": "client-request",
        "rpcId": "prompt-conflict",
        "method": "session.prompt",
        "payload": {
            "sessionId": "dsh-a",
            "requestId": "request-test_prompt_admission_conflict_happens_before_draft_materialization",
            "mode": "queue",
            "content": [{"type": "text", "text": "hello"}],
        },
    }

    async def materialize(*_args):
        materialized.append(True)
        return context

    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_args: context)
    monkeypatch.setattr(dsh_web.Agents, "get_draft_session_by_route_id", lambda *_args: context.session)
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_args: None)
    monkeypatch.setattr(dsh_web, "_model_for_chat", lambda *_args: ("flash-alias", {}))
    monkeypatch.setattr(
        dsh_web, "ensure_sufficient_credit", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        dsh_web,
        "_stable_prompt_ids",
        lambda *_args: ("user-message", "assistant-message"),
    )
    monkeypatch.setattr(dsh_web, "assigned_harness_worker", lambda *_args: None)
    monkeypatch.setattr(
        dsh_web,
        "prepare_agent_run",
        lambda **_kwargs: (_ for _ in ()).throw(
            dsh_web.AgentRunConflict("busy", code=(
                "user-concurrency-limit" if previous_result == "busy" else "agent_message_run_terminal"
            ), run_id="previous-run", status="failed")
        ),
    )
    monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", materialize)

    original_error = {"code": "internal", "message": "Tool registration failed", "details": {}}
    previous = SimpleNamespace(id="previous-run", status="failed", error=original_error)
    monkeypatch.setattr(dsh_web.Agents, "get_run", lambda *_args, **_kwargs: previous)
    receipt = None if previous_result == "failed_before_admission" else SimpleNamespace(
        data={"ok": previous_result == "accepted", "error": original_error})
    monkeypatch.setattr(dsh_web.Agents, "get_event_by_dedupe_key", lambda *_args, **_kwargs: receipt)

    response = asyncio.run(
        dsh_web._handoff_scoped_prompt(request, _user(), context, envelope)
    )

    body = json.loads(response.body)
    if previous_result == "busy":
        assert body["result"]["error"]["code"] == "agent-busy"
    elif previous_result == "accepted":
        assert body["result"] == {"ok": True, "value": {"accepted": True}}
    else:
        assert body["result"]["error"]["code"] == "internal"
        assert body["result"]["error"]["message"] == "Tool registration failed"
    assert materialized == []


def test_prompt_enqueue_failure_invokes_exact_draft_rollback(monkeypatch):
    context = _model_context()
    context = dsh_web.DshChatContext(
        chat_id="draft-" + "9" * 32,
        chat=context.chat,
        session=context.session,
    )
    run = SimpleNamespace(id="run-a", current_turn=1)
    rolled_back = []
    request = _surface_request(
        app=SimpleNamespace(state=SimpleNamespace(local_agent_dispatcher=object()))
    )
    envelope = {
        "type": "client-request",
        "rpcId": "prompt-enqueue-failure",
        "method": "session.prompt",
        "payload": {
            "sessionId": "dsh-a",
            "requestId": "request-test_prompt_enqueue_failure_invokes_exact_draft_rollback",
            "mode": "queue",
            "content": [{"type": "text", "text": "hello"}],
        },
    }

    async def enqueue(*_args):
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_args: context)
    monkeypatch.setattr(dsh_web.Agents, "get_draft_session_by_route_id", lambda *_args: context.session)
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_args: None)
    monkeypatch.setattr(dsh_web, "_model_for_chat", lambda *_args: ("flash-alias", {}))
    monkeypatch.setattr(
        dsh_web, "ensure_sufficient_credit", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        dsh_web,
        "_stable_prompt_ids",
        lambda *_args: ("user-message", "assistant-message"),
    )
    monkeypatch.setattr(dsh_web, "assigned_harness_worker", lambda *_args: None)
    admitted = []

    def prepare(**kwargs):
        admitted.append(kwargs)
        return run, True

    monkeypatch.setattr(dsh_web, "prepare_agent_run", prepare)
    monkeypatch.setattr(
        dsh_web,
        "_materialize_dsh_draft",
        lambda *_args: asyncio.sleep(0, result=context),
    )
    monkeypatch.setattr(dsh_web, "enqueue_local_agent_run", enqueue)
    monkeypatch.setattr(
        dsh_web.Agents,
        "rollback_draft_admission",
        lambda run_id, **values: rolled_back.append((run_id, values)) or True,
    )
    monkeypatch.setattr(
        dsh_web,
        "finish_agent_run",
        lambda *_args, **_kwargs: pytest.fail(
            "rolled-back run must not be failed twice"
        ),
    )

    response = asyncio.run(
        dsh_web._handoff_scoped_prompt(request, _user(), context, envelope)
    )

    body = json.loads(response.body)
    assert body["result"]["error"]["code"] == "internal"
    assert admitted[0]["metadata"]["dsh_unmaterialized_draft"] is True
    assert "dsh_title_expected" not in admitted[0]["metadata"]
    assert "dsh_tags_expected" not in admitted[0]["metadata"]
    assert rolled_back == [
        (
            "run-a",
            {
                "user_id": "user-a",
                "chat_id": context.chat_id,
            },
        )
    ]


def test_first_prompt_waits_for_native_admission_after_one_enqueue(monkeypatch):
    context = _model_context()
    context = dsh_web.DshChatContext(
        chat_id="draft-" + "8" * 32,
        chat=context.chat,
        session=context.session,
    )
    run = SimpleNamespace(id="run-title", current_turn=1, chat_id=context.chat_id)
    request = _surface_request(
        app=SimpleNamespace(state=SimpleNamespace(local_agent_dispatcher=object()))
    )
    envelope = {
        "type": "client-request",
        "rpcId": "prompt-title",
        "method": "session.prompt",
        "payload": {
            "sessionId": "dsh-a",
            "requestId": "request-test_first_prompt_waits_for_native_admission_after_one_enqueue",
            "mode": "queue",
            "content": [{"type": "text", "text": "summarize the runtime"}],
        },
    }
    created = iter((True, False))
    enqueued = []
    receipts = []

    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", lambda *_args: context)
    monkeypatch.setattr(dsh_web.Agents, "get_draft_session_by_route_id", lambda *_args: context.session)
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_args: None)
    monkeypatch.setattr(dsh_web, "_model_for_chat", lambda *_args: ("flash-alias", {}))
    monkeypatch.setattr(
        dsh_web, "ensure_sufficient_credit", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        dsh_web,
        "_stable_prompt_ids",
        lambda *_args: ("user-message", "assistant-message"),
    )
    monkeypatch.setattr(dsh_web, "assigned_harness_worker", lambda *_args: None)
    monkeypatch.setattr(
        dsh_web,
        "prepare_agent_run",
        lambda **_kwargs: (run, next(created)),
    )
    monkeypatch.setattr(
        dsh_web,
        "_materialize_dsh_draft",
        lambda *_args: asyncio.sleep(0, result=context),
    )
    monkeypatch.setattr(
        dsh_web,
        "enqueue_local_agent_run",
        lambda _app, run_id: asyncio.sleep(0, result=enqueued.append(run_id)),
    )
    async def native_admission(_request, user, admitted_run, rpc_id):
        assert enqueued == ["run-title"]
        receipts.append((user.id, admitted_run.id, rpc_id))
        return dsh_web._rpc_ok(rpc_id, {"accepted": True})

    monkeypatch.setattr(
        dsh_web, "_wait_for_prompt_admission", native_admission
    )

    first = asyncio.run(
        dsh_web._handoff_scoped_prompt(request, _user(), context, envelope)
    )
    second = asyncio.run(
        dsh_web._handoff_scoped_prompt(request, _user(), context, envelope)
    )

    assert json.loads(first.body)["result"]["value"] == {"accepted": True}
    assert json.loads(second.body)["result"]["value"] == {"accepted": True}
    assert enqueued == ["run-title"]
    assert receipts == [
        ("user-a", "run-title", "prompt-title"),
        ("user-a", "run-title", "prompt-title"),
    ]


def test_workspace_open_keeps_a_browser_draft_ephemeral(monkeypatch):
    context = _model_context()
    context = dsh_web.DshChatContext(
        chat_id="draft-" + "a" * 32,
        chat=context.chat,
        session=context.session,
    )
    materialized = []

    async def materialize(given_context, user, model_id):
        materialized.append((given_context.chat_id, user.id, model_id))
        return given_context

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", materialize)
    monkeypatch.setattr(
        dsh_web,
        "_embedded_model_directory_scope",
        lambda *_args: {"cache_key": "owner-a", "cache_revision": "authorized-a"},
    )
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": None,
            "root": value.workspace_root,
            "locked": False,
            "projects": [],
        },
    )

    result = asyncio.run(
        dsh_web.dsh_chat_workspace(SimpleNamespace(), context.chat_id, _user())
    )

    assert result["root"] == context.workspace_root
    assert materialized == []


def test_workspace_binding_keeps_persisted_blank_draft_on_new_chat(monkeypatch):
    draft_id = "draft-" + "c" * 32
    original = _model_context()
    context = dsh_web.DshChatContext(
        chat_id=draft_id,
        chat=original.chat,
        session=SimpleNamespace(
            **{
                **vars(original.session),
                "id": "persisted-draft-session",
                "chat_id": None,
            }
        ),
    )
    monkeypatch.setattr(
        dsh_web.Projects, "get_projects_by_user_id", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_args: [])
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_args: None)

    payload = dsh_web._workspace_binding_payload(_user(), context)

    assert payload["chatPath"] == "/"


def test_workspace_binding_opens_history_after_draft_materializes(monkeypatch):
    draft_id = "draft-" + "c" * 32
    original = _model_context()
    context = dsh_web.DshChatContext(
        chat_id=draft_id,
        chat=original.chat,
        session=SimpleNamespace(
            **{
                **vars(original.session),
                "id": "materialized-session",
                "chat_id": draft_id,
            }
        ),
    )
    monkeypatch.setattr(
        dsh_web.Projects, "get_projects_by_user_id", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_args: [])
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_args, **_kwargs: False)

    payload = dsh_web._workspace_binding_payload(_user(), context)

    assert payload["chatPath"] == f"/c/{draft_id}"


def test_terminal_lease_sets_scoped_cwd_and_deletes_on_close(monkeypatch):
    original = _model_context()
    context = dsh_web.DshChatContext(
        chat_id="draft-" + "b" * 32,
        chat=original.chat,
        session=original.session,
    )
    target = SimpleNamespace()
    calls = []
    materialized = []

    async def materialize(given_context, user, model_id):
        materialized.append((given_context.chat_id, user.id, model_id))
        return given_context

    async def resolve_target(*_args, **_kwargs):
        return target

    async def delete_terminal(given_target, terminal_id):
        calls.append(("delete", given_target, terminal_id, None))

    async def terminal_http(given_target, method, path, terminal_id, *, payload=None, sandbox_mode=None):
        calls.append((method, given_target, terminal_id, (path, payload)))
        if path == "api/terminals":
            return 200, json.dumps({"id": terminal_id}).encode()
        return 200, b"{}"

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", materialize)
    monkeypatch.setattr(dsh_web.Agents, "get_draft_session_by_route_id", lambda *_args: context.session)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_delete_terminal", delete_terminal)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    async def scenario():
        created = await dsh_web.create_dsh_chat_terminal(
            SimpleNamespace(), "chat-a", _user()
        )
        response = await dsh_web.close_dsh_chat_terminal(
            SimpleNamespace(query_params={"lease": created["lease"]}),
            "chat-a",
            _user(),
        )
        return created, response

    created, response = asyncio.run(scenario())
    terminal_id = dsh_web._terminal_session_id(
        "user-a", context.chat_id, context.workspace_root
    )
    assert response.status_code == 204
    assert created["wsPath"].endswith(f"lease={created['lease']}")
    assert materialized == []
    assert calls == [
        (
            "GET",
            target,
            terminal_id,
            (f"api/terminals/{terminal_id}", None),
        ),
        ("GET", target, terminal_id, ("files/cwd", None)),
        ("delete", target, terminal_id, None),
        (
            "POST",
            target,
            terminal_id,
            ("files/mkdir", {"path": context.workspace_root}),
        ),
        ("POST", target, terminal_id, ("files/cwd", {"path": context.workspace_root})),
        ("POST", target, terminal_id, ("api/terminals", None)),
        ("delete", target, terminal_id, None),
    ]


def test_terminal_invalid_create_response_deletes_the_new_pty(monkeypatch):
    context = _model_context()
    deleted = []

    async def resolve_target(*_args, **_kwargs):
        return SimpleNamespace()

    async def delete_terminal(_target, terminal_id):
        deleted.append(terminal_id)

    async def terminal_http(_target, _method, path, _terminal_id, *, payload=None, sandbox_mode=None):
        return (200, b"not-json") if path == "api/terminals" else (200, b"{}")

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_delete_terminal", delete_terminal)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    with pytest.raises(HTTPException, match="Invalid terminal response"):
        asyncio.run(
            dsh_web.create_dsh_chat_terminal(SimpleNamespace(), "chat-a", _user())
        )

    terminal_id = dsh_web._terminal_session_id(
        "user-a", context.chat_id, context.workspace_root
    )
    assert deleted == [terminal_id, terminal_id]


def test_terminal_open_reuses_live_terminal_for_same_workspace(monkeypatch):
    context = _model_context()
    target = SimpleNamespace()
    calls = []

    async def resolve_target(*_args, **_kwargs):
        return target

    async def terminal_http(_target, method, path, terminal_id, *, payload=None, sandbox_mode=None):
        calls.append((method, path, payload))
        if method == "GET" and path.startswith("api/terminals/"):
            return 200, json.dumps({"id": terminal_id}).encode()
        if method == "GET" and path == "files/cwd":
            return 200, json.dumps({"cwd": context.workspace_root}).encode()
        raise AssertionError(f"unexpected terminal RPC: {method} {path}")

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    async def scenario():
        first = await dsh_web.create_dsh_chat_terminal(
            SimpleNamespace(), "chat-a", _user()
        )
        second = await dsh_web.create_dsh_chat_terminal(
            SimpleNamespace(), "chat-a", _user()
        )
        return first, second

    first, second = asyncio.run(scenario())
    assert first["wsPath"].split("lease=")[0] == second["wsPath"].split("lease=")[0]
    assert first["lease"] != second["lease"]
    terminal_id = dsh_web._terminal_session_id(
        "user-a", context.chat_id, context.workspace_root
    )
    assert calls == [
        ("GET", f"api/terminals/{terminal_id}", None),
        ("GET", "files/cwd", None),
        ("GET", f"api/terminals/{terminal_id}", None),
        ("GET", "files/cwd", None),
    ]


def test_terminal_tabs_use_independent_bounded_leases(monkeypatch):
    context = _model_context()
    target = SimpleNamespace()
    observed_ids = []

    async def resolve_target(*_args, **_kwargs):
        return target

    async def terminal_http(_target, method, path, terminal_id, *, payload=None, sandbox_mode=None):
        observed_ids.append(terminal_id)
        if method == "GET" and path.startswith("api/terminals/"):
            return 200, json.dumps({"id": terminal_id}).encode()
        if method == "GET" and path == "files/cwd":
            return 200, json.dumps({"cwd": context.workspace_root}).encode()
        if method == "DELETE" and path == f"api/terminals/{terminal_id}":
            return 204, b""
        raise AssertionError(f"unexpected terminal RPC: {method} {path}")

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    async def scenario():
        async def body():
            return b'{"slot":1}'

        created = await dsh_web.create_dsh_chat_terminal(
            SimpleNamespace(body=body), "chat-a", _user()
        )
        response = await dsh_web.close_dsh_chat_terminal(
            SimpleNamespace(query_params={"slot": "1", "lease": created["lease"]}),
            "chat-a",
            _user(),
        )
        return created, response

    created, response = asyncio.run(scenario())
    primary_id = dsh_web._terminal_session_id(
        "user-a", context.chat_id, context.workspace_root
    )
    tab_id = dsh_web._terminal_session_id(
        "user-a", context.chat_id, context.workspace_root, 1
    )
    assert response.status_code == 204
    assert "slot=1" in created["wsPath"]
    assert "slot=1" in created["closePath"]
    assert primary_id != tab_id
    assert observed_ids == [tab_id, tab_id, tab_id]

    for value in (-1, 4, "4", True, "other"):
        with pytest.raises(HTTPException, match="Invalid terminal slot"):
            dsh_web._terminal_slot(value)


def test_terminal_redis_lease_crosses_post_websocket_and_delete_workers(monkeypatch):
    context = _model_context()
    target = SimpleNamespace()
    redis = _TerminalLeaseRedis()
    deleted = []

    async def resolve_target(*_args, **_kwargs):
        return target

    async def terminal_http(_target, method, path, terminal_id, *, payload=None, sandbox_mode=None):
        if method == "GET" and path.startswith("api/terminals/"):
            return 200, json.dumps({"id": terminal_id}).encode()
        if method == "GET" and path == "files/cwd":
            return 200, json.dumps({"cwd": context.workspace_root}).encode()
        raise AssertionError(f"unexpected terminal RPC: {method} {path}")

    async def delete_terminal(_target, terminal_id):
        deleted.append(terminal_id)

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)
    monkeypatch.setattr(dsh_web, "_delete_terminal", delete_terminal)

    def request(**values):
        return SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(redis=redis)), **values
        )

    async def scenario():
        created = await dsh_web.create_dsh_chat_terminal(request(), "chat-a", _user())
        key = dsh_web._terminal_key("user-a", context.chat_id, context.workspace_root)
        terminal_id = dsh_web._terminal_session_id(
            "user-a", context.chat_id, context.workspace_root
        )
        # The attach helper has no dependency on POST worker memory.
        dsh_web._terminal_leases.clear()
        assert await dsh_web._attach_terminal_lease(
            redis, key, terminal_id, created["lease"]
        )
        assert await dsh_web._terminal_lease_matches(
            redis, key, terminal_id, created["lease"], "attached"
        )
        response = await dsh_web.close_dsh_chat_terminal(
            request(query_params={"lease": created["lease"]}),
            "chat-a",
            _user(),
        )
        return created, response, terminal_id

    created, response, terminal_id = asyncio.run(scenario())
    assert created["lease"]
    assert response.status_code == 204
    assert redis.values == {}
    assert deleted == [terminal_id]


def test_stale_terminal_socket_cannot_release_new_generation():
    redis = _TerminalLeaseRedis()

    async def scenario():
        key = dsh_web._terminal_key("user-a", "chat-a", "/workspace/a")
        terminal_id = dsh_web._terminal_session_id("user-a", "chat-a", "/workspace/a")
        await dsh_web._issue_terminal_lease(redis, key, terminal_id, "old-generation")
        assert await dsh_web._attach_terminal_lease(
            redis, key, terminal_id, "old-generation"
        )
        await dsh_web._issue_terminal_lease(redis, key, terminal_id, "new-generation")
        released = await dsh_web._release_terminal_lease(
            redis,
            key,
            terminal_id,
            "old-generation",
            "created",
            "attached",
        )
        current = await dsh_web._terminal_lease_matches(
            redis, key, terminal_id, "new-generation", "created"
        )
        return released, current

    released, current = asyncio.run(scenario())
    assert released is False
    assert current is True


def test_terminal_lock_outlives_the_bounded_cold_create_path():
    # Reuse probe (2), stale cleanup (1), setup (2), create (1), and malformed
    # create cleanup (1) can each consume the 15-second Terminal HTTP deadline.
    assert dsh_web._TERMINAL_LOCK_SECONDS > 7 * 15


def test_embedded_model_metadata_is_ready_before_directory_rpc(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Claude Sonnet",
        "urlIdx": 1,
        "api_type": "responses",
        "info": {
            "id": "flash-alias",
            "meta": {
                "description": "Claude Sonnet: Fast coding model",
                "profile_image_url": "/irrelevant-admin-value",
            },
        },
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)

    metadata = dsh_web._embedded_model_metadata(request, _user(), _model_context())
    cache_key = metadata.pop("cache_key")
    cache_revision = metadata.pop("cache_revision")

    provider = dsh_web.managed_dsh_provider_name("flash-alias")
    icon_url = "/api/v1/models/group/profile/image?name=Default"
    assert metadata == {
        "identity": {
            "provider": provider,
            "model": "flash-alias",
            "name": "Claude Sonnet",
            "groupLabel": "Default",
            "isImageModel": False,
            "webToolDefaults": {"fetch": True},
        },
        "description": "Fast coding model",
        "icon_url": icon_url,
        "icon_urls": {
            json.dumps([provider, "flash-alias"], separators=(",", ":")): icon_url,
            json.dumps(
                [dsh_web._public_dsh_group_name("flash-alias", model), "flash-alias"],
                separators=(",", ":"),
            ): icon_url,
        },
        "icon_by_id": {"flash-alias": icon_url},
    }

    html = dsh_web.rewrite_dsh_html(
        "<html><head></head><body></body></html>",
        session_id="dsh-a",
        embedded=True,
        model_icon_url=metadata["icon_url"],
        model_identity=metadata["identity"],
        model_description=metadata["description"],
        model_icon_urls=metadata["icon_urls"],
        model_icon_by_id=metadata["icon_by_id"],
        model_directory_cache_key=cache_key,
        model_directory_revision=cache_revision,
        chat_title="Generated title",
    )
    assert "window.__DSH_MODEL_IDENTITY__" in html
    assert 'window.__DSH_MODEL_DESCRIPTION__ = "Fast coding model"' in html
    assert "window.__DSH_MODEL_ICON_URLS__" in html
    assert "window.__DSH_MODEL_DIRECTORY_CACHE_KEY__" in html
    assert "window.__DSH_MODEL_DIRECTORY_REVISION__" in html
    assert 'window.__WANGH_CHAT_TITLE__ = "Generated title"' in html
    assert "wanghEmbeddedFetch" not in html
    assert "wangh:dsh:prompt-accepted" not in html
    assert html.index("window.__DSH_MODEL_IDENTITY__") < html.index("</head>")
    assert '"webToolDefaults": {"fetch": true}' in html

    model["info"]["meta"]["capabilities"] = {
        "web_fetch": False,
        "web_search": True,
    }
    expected_defaults = {"fetch": True}
    request = _request({"flash-alias": model})
    updated = dsh_web._embedded_model_metadata(request, _user(), _model_context())
    assert updated["identity"]["webToolDefaults"] == expected_defaults
    projected = dsh_web._project_model_page_display("flash-alias", model, {})
    assert projected["webToolDefaults"] == expected_defaults


def test_directory_scope_preserves_authorized_revision_without_display_work(monkeypatch):
    models = {
        "flash-alias": {"id": "flash-alias", "name": "Flash", "urlIdx": 1, "api_type": "responses"},
        "pro-alias": {"id": "pro-alias", "name": "Pro", "urlIdx": 1, "api_type": "responses"},
    }
    request = _request(models)
    user = _user()
    authorized = dict(models)
    calls = []

    def catalog(given_request, given_user, *, include_images):
        assert (given_request, given_user, include_images) == (request, user, True)
        calls.append(given_user.id)
        return authorized

    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", catalog)
    metadata = dsh_web._embedded_model_metadata(request, user, _model_context())
    assert calls == [user.id]
    expected = {key: metadata[key] for key in ("cache_key", "cache_revision")}
    monkeypatch.setattr(dsh_web, "_model_icon_url", lambda *_args: pytest.fail("Directory scope must not construct icons"))
    assert dsh_web._embedded_model_directory_scope(request, user) == expected

    authorized.pop("pro-alias")
    reduced = dsh_web._embedded_model_directory_scope(request, user)
    assert reduced["cache_key"] == expected["cache_key"]
    assert reduced["cache_revision"] != expected["cache_revision"]

    authorized["flash-alias"]["info"] = {
        "meta": {"capabilities": {"web_fetch": False}}
    }
    changed_defaults = dsh_web._embedded_model_directory_scope(request, user)
    assert changed_defaults["cache_key"] == reduced["cache_key"]
    assert changed_defaults["cache_revision"] == reduced["cache_revision"]

    user.id = "user-b"
    other_owner = dsh_web._embedded_model_directory_scope(request, user)
    assert other_owner["cache_key"] != changed_defaults["cache_key"]
    assert other_owner["cache_revision"] == changed_defaults["cache_revision"]


def test_initial_model_selection_uses_managed_route_without_unvalidated_user_effort(
    monkeypatch,
):
    model = {
        "id": "flash-alias",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    context = _model_context()
    observed = []
    user = SimpleNamespace(
        id="user-a",
        settings={"wangh": {"reasoning_efforts": {"flash-alias": "max"}}},
    )

    async def target_rpc(_target, method, payload, *, rpc_id):
        observed.append((method, payload, rpc_id))
        return {"selected": payload}

    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: user)
    selected = asyncio.run(
        dsh_web._select_initial_context_model(SimpleNamespace(), request, user, context)
    )

    assert [item[0] for item in observed] == ["session.selectModel"]
    assert observed[0][1] == {
        "sessionId": "dsh-a",
        "provider": dsh_web.managed_dsh_provider_name("flash-alias"),
        "model": "flash-alias",
    }
    assert selected == observed[0][1]


def test_initial_model_selection_uses_adapter_default_without_catalog_round_trip(
    monkeypatch,
):
    model = {
        "id": "flash-alias",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    context = _model_context()
    observed = []
    remembered = []
    user = SimpleNamespace(
        id="user-a",
        settings={"wangh": {"reasoning_efforts": {}}},
    )

    async def target_rpc(_target, method, payload, *, rpc_id):
        observed.append((method, payload, rpc_id))
        return {"selected": {**payload, "reasoningEffort": "high"}}

    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: user)
    monkeypatch.setattr(
        dsh_web,
        "_remember_reasoning_effort",
        lambda _user, model_id, effort: remembered.append((model_id, effort)),
    )

    selected = asyncio.run(
        dsh_web._select_initial_context_model(SimpleNamespace(), request, user, context)
    )

    assert [item[0] for item in observed] == ["session.selectModel"]
    assert observed[0][1] == {
        "sessionId": "dsh-a",
        "provider": dsh_web.managed_dsh_provider_name("flash-alias"),
        "model": "flash-alias",
    }
    assert selected == {**observed[0][1], "reasoningEffort": "high"}
    assert remembered == [("flash-alias", "high")]


def test_initial_model_selection_does_not_retry_a_rejected_selection(monkeypatch):
    model = {
        "id": "flash-alias",
        "urlIdx": 1,
        "api_type": "responses",
    }
    request = _request({"flash-alias": model})
    context = _model_context()
    user = SimpleNamespace(
        id="user-a",
        settings={"wangh": {"reasoning_efforts": {"flash-alias": "stale"}}},
    )
    calls = []

    async def target_rpc(_target, method, payload, *, rpc_id):
        calls.append((method, payload, rpc_id))
        raise RuntimeError("unsupported effort")

    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)

    with pytest.raises(RuntimeError, match="unsupported effort"):
        asyncio.run(
            dsh_web._select_initial_context_model(
                SimpleNamespace(), request, user, context
            )
        )

    assert len(calls) == 1
    assert "reasoningEffort" not in calls[0][1]


@pytest.mark.parametrize("saved_defaults,outcome", [
    (False, "healthy"), (True, "healthy"), (True, "model-failure"),
    (True, "capability-failure"), (False, "catalog-transient"),
    (True, "cancel"), (False, "upstream-failure"),
])
def test_draft_create_overlaps_catalog_but_waits_for_model_and_capabilities(
    monkeypatch, saved_defaults, outcome,
):
    context = _model_context()
    context.session.id = None
    user = _user()
    user.settings = ({"wangh": {"agent_modes": {
        "capability_defaults": {"minimal": {"fetch": True}},
    }}} if saved_defaults else {})
    draft = {"harness_session_id": context.harness_session_id, "model_id": "flash-alias"}
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, context.chat_id): draft})
    model = {"id": "flash-alias", "urlIdx": 1, "api_type": "responses"}
    request = _request({"flash-alias": model})
    request.method, request.headers, request.url = "POST", {}, SimpleNamespace(query="")
    request_body = json.dumps({"type": "client-request", "rpcId": "parallel-create",
        "method": "session/create", "payload": {"args": {"request": {}}}}).encode()
    request.body = lambda: asyncio.sleep(0, result=request_body)
    target = dsh_web.DshProxyTarget(base_url="http://dsh.test", headers={}, connection={},
        policy_id="policy-a", context_id="default", direct=False)

    async def exercise():
        entered = {stage: asyncio.Event() for stage in ("catalog", "create", "model", "capabilities")}
        release = {stage: asyncio.Event() for stage in entered}
        settled = set()
        calls = []
        create_read = asyncio.Event()

        async def wait(stage):
            entered[stage].set()
            try:
                await release[stage].wait()
            finally:
                settled.add(stage)

        async def resolve(*_args, **_kwargs):
            calls.append("target")
            return target

        async def sync(_request, _user, _context, *, target):
            await wait("catalog")
            if outcome == "catalog-transient":
                raise RuntimeError("temporary settings reconciliation failure")

        async def rpc(_target, method, payload, *, rpc_id):
            calls.append(method)
            if method == "session.projections":
                return None
            if method == "session.create":
                assert payload["sessionId"] == context.harness_session_id
                assert payload["agentPreset"] == "minimal"
                assert payload["permissionPreset"] == "workspace-write"
                await wait("create")
                if outcome == "upstream-failure":
                    raise dsh_web.aiohttp.ClientConnectionError("create transport failed")
                create_read.set()
                return {"sessionId": context.harness_session_id}
            if method == "session.list":
                return {"items": []}
            if method == "session.selectModel":
                assert "catalog" in settled
                assert payload == {"sessionId": context.harness_session_id,
                    "provider": dsh_web.managed_dsh_provider_name("flash-alias"), "model": "flash-alias"}
                await wait("model")
                if outcome == "model-failure":
                    raise RuntimeError("model selection rejected")
                return {"selected": payload}
            if method == "tool.list":
                return {"tools": [{"name": "read", "required": True},
                    {"name": "web_search", "group": "search", "enabled": False}]}
            assert method == "tool.select"
            assert payload["tools"] == ["read", "web_search"]
            await wait("capabilities")
            if outcome == "capability-failure":
                raise RuntimeError("capability selection rejected")
            return payload

        class Upstream:
            status = 200
            headers = {"content-type": "application/json"}

            async def read(self):
                create_read.set()
                return json.dumps({"rpcId": "parallel-create", "result": {
                    "ok": True, "value": {"sessionId": context.harness_session_id},
                }}).encode()

            def release(self):
                pass

        class Proxy:
            async def request(self, *_args, **kwargs):
                forwarded = json.loads(kwargs["data"])["payload"]["args"]["request"]
                assert forwarded["sessionId"] == context.harness_session_id
                assert forwarded["agentPreset"] == "minimal"
                assert forwarded["permissionPreset"] == "workspace-write"
                await wait("create")
                if outcome == "upstream-failure":
                    raise dsh_web.aiohttp.ClientConnectionError("create transport failed")
                return Upstream()

        async def proxy():
            return Proxy()

        monkeypatch.setattr(dsh_web, "_resolve_target", resolve)
        monkeypatch.setattr(dsh_web, "_sync_managed_model_routes", sync)
        monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
        monkeypatch.setattr(dsh_web, "_get_proxy_session", proxy)
        task = asyncio.create_task(dsh_web._proxy_http(request, "api/session/create", user, context=context))
        try:
            await asyncio.wait_for(entered["catalog"].wait(), 1)
            await asyncio.wait_for(entered["create"].wait(), 1)
            assert not entered["model"].is_set()
            assert not task.done()
            assert calls.count("target") == 1
            if outcome == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert {"catalog", "create"} <= settled
                assert "native_harness_session_id" not in draft
                return
            release["create"].set()
            if outcome == "upstream-failure":
                with pytest.raises(HTTPException) as unavailable:
                    await task
                assert unavailable.value.status_code == 503
                assert "catalog" in settled
                assert not entered["model"].is_set()
                assert "native_harness_session_id" not in draft
                return
            await asyncio.wait_for(create_read.wait(), 1)
            assert not entered["model"].is_set()
            assert not task.done()
            release["catalog"].set()
            await asyncio.wait_for(entered["model"].wait(), 1)
            assert "native_harness_session_id" not in draft
            assert not task.done()
            release["model"].set()
            if saved_defaults and outcome != "model-failure":
                await asyncio.wait_for(entered["capabilities"].wait(), 1)
                assert "native_harness_session_id" not in draft
                assert not task.done()
                release["capabilities"].set()
            response = await task
            failed = outcome in {"model-failure", "capability-failure"}
            assert json.loads(response.body)["result"]["ok"] is not failed
            assert ("native_harness_session_id" in draft) is not failed
            assert ("pending_mode_defaults" in draft) is (saved_defaults and failed)
            if outcome == "model-failure":
                assert not entered["capabilities"].is_set()
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(exercise())


@pytest.mark.parametrize("fetch_enabled", [True, False])
@pytest.mark.parametrize("kind", ["fresh", "resumed", "resumed-initialized", "history", "restored", "native-defaults", "custom", "retry", "retry-custom", "retry-restarted"])
def test_session_create_selects_model_but_applies_defaults_only_to_fresh_chats(monkeypatch, kind, fetch_enabled):
    context = _model_context()
    user = _user()
    user.settings = {"wangh": {"agent_modes": {
        "capability_defaults": {"minimal": {"fetch": True}},
        "items": {"research": {"base": "minimal", "tools": ["read"]}},
    }}}
    if kind == "native-defaults":
        user.settings = {}
    if kind in {"custom", "retry-custom"}:
        context.session.context_state = {"agent_mode": "research", "agent_preset": "minimal"}
    draft = {"harness_session_id": context.harness_session_id}
    if kind in {"resumed", "resumed-initialized"}:
        draft["native_harness_session_id"] = context.harness_session_id
    if kind == "resumed-initialized":
        draft["initialized_model_id"] = context.session.model_id
    if kind != "history":
        context.session.id = None
    monkeypatch.setattr(dsh_web, "_draft_contexts", {
        (user.id, context.chat_id): draft,
    } if kind != "history" else {})
    request_body = json.dumps(
        {
            "type": "client-request",
            "rpcId": "create-1",
            "method": "session/create",
            "payload": {"args": {"request": {}}},
        }
    ).encode()
    request = _surface_request(
        model={"id": "flash-alias", "api_type": "responses", "info": {"meta": {"capabilities": {"web_fetch": fetch_enabled}}}},
        method="POST",
        headers={},
        url=SimpleNamespace(query=""),
        body=lambda: asyncio.sleep(0, result=request_body),
    )
    target = dsh_web.DshProxyTarget(
        base_url="http://dsh.test",
        headers={},
        connection={},
        policy_id="policy-a",
        context_id="default",
        direct=False,
    )
    upstream_body = json.dumps(
        {
            "type": "server-response",
            "rpcId": "create-1",
            "result": {"ok": True, "value": {"sessionId": "dsh-a"}},
        }
    ).encode()
    selected = []
    applied = []
    checked = []
    native_exists = kind in {"restored", "resumed", "resumed-initialized", "history"}
    native_preset = "standard" if kind == "restored" else "minimal"

    async def target_rpc(_target, method, payload, *, rpc_id):
        nonlocal native_exists
        if method == "session.projections":
            if not native_exists:
                return None
            return {"kind": "sequenced", "asOfSeq": 4, "values": {"agentPreset": native_preset}}
        if method == "session.create":
            assert not native_exists
            assert payload["webToolDefaults"] == {"fetch": True}
            native_exists = True
            return {"sessionId": payload["sessionId"]}
        assert method == "session.list"
        checked.append(payload)
        return {"items": [{"sessionId": "dsh-a", "projections": {
            "kind": "cached", "asOfSeq": 3, "values": {"agentPreset": "minimal"},
        }}] if native_exists else []}

    class UpstreamResponse:
        status = 200
        headers = {"content-type": "application/json"}

        async def read(self):
            return upstream_body

        def release(self):
            return None

    class ProxySession:
        async def request(self, *_args, **_kwargs):
            nonlocal native_exists
            forwarded = json.loads(_kwargs["data"])["payload"]["args"]["request"]
            assert forwarded["webToolDefaults"] == {"fetch": True}
            if kind == "restored":
                assert forwarded["agentPreset"] == "standard"
            if kind == "history" or draft.get("native_harness_session_id") == "dsh-a":
                assert "timeout" not in _kwargs
            else:
                assert _kwargs["timeout"].total == 25
            native_exists = True
            return UpstreamResponse()

    async def resolve_target(*_args, **_kwargs):
        return target

    async def get_proxy_session():
        return ProxySession()

    async def ensure_catalog(*_args, **_kwargs):
        return None

    async def select_initial(*_args, **_kwargs):
        selected.append(True)
        return {"provider": "managed", "model": "flash-alias"}

    async def apply_capabilities(_target, _user, session_id, mode_id, writing=False):
        applied.append((session_id, mode_id))
        if kind.startswith("retry") and len(applied) == 1:
            raise RuntimeError("temporary capability selection failure")

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_get_proxy_session", get_proxy_session)
    monkeypatch.setattr(dsh_web, "_ensure_model_catalog", ensure_catalog)
    monkeypatch.setattr(dsh_web, "_select_initial_context_model", select_initial)
    monkeypatch.setattr(dsh_web, "_apply_agent_mode_capabilities", apply_capabilities)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)

    response = asyncio.run(
        dsh_web._proxy_http(request, "api/session/create", user, context=context)
    )

    assert selected == ([] if kind == "resumed-initialized" else [True])
    mode_id = "research" if kind in {"custom", "retry-custom"} else "minimal"
    if kind.startswith("retry"):
        assert applied == [("dsh-a", mode_id)]
        assert json.loads(response.body)["result"]["ok"] is False
        assert "native_harness_session_id" not in draft
        assert draft["pending_mode_defaults"] == {"session_id": "dsh-a", "mode_id": mode_id}
        if kind == "retry-restarted":
            # Restart discards local initialization facts; existing native
            # choices then win over unknown or partly applied defaults.
            draft.pop("pending_mode_defaults")
        else:
            # Retry retains the initializing mode even if account defaults
            # change while the failed request is being retried.
            user.settings["wangh"]["agent_modes"]["default"] = "standard"
        response = asyncio.run(dsh_web._proxy_http(request, "api/session/create", user, context=context))
        assert json.loads(response.body)["result"]["ok"] is True
        attempts = 1 if kind == "retry-restarted" else 2
        assert applied == [("dsh-a", mode_id)] * attempts
        assert len(checked) == (2 if kind == "retry-restarted" else 1)
        assert draft["native_harness_session_id"] == "dsh-a"
        assert "pending_mode_defaults" not in draft
        asyncio.run(dsh_web._proxy_http(request, "api/session/create", user, context=context))
        assert applied == [("dsh-a", mode_id)] * attempts
        return
    assert applied == ([("dsh-a", mode_id)] if kind in {"fresh", "custom"} else [])
    checks_existing = kind not in {"resumed", "resumed-initialized", "history", "native-defaults"}
    assert checked == ([{"sessionIds": ["dsh-a"]}] if checks_existing else [])
    assert response.status_code == 200
    assert json.loads(response.body)["result"]["value"]["sessionId"] == "dsh-a"
    # Reopening the same initialized draft never replays account defaults.
    asyncio.run(dsh_web._proxy_http(request, "api/session/create", user, context=context))
    assert applied == ([("dsh-a", mode_id)] if kind in {"fresh", "custom"} else [])
    assert checked == ([{"sessionIds": ["dsh-a"]}] if checks_existing else [])
    if kind == "resumed-initialized":
        assert selected == []
        context.session.model_id = "changed-model"
        asyncio.run(dsh_web._proxy_http(request, "api/session/create", user, context=context))
        assert selected == [True]


def test_draft_create_route_serializes_initialization_and_retries(monkeypatch):
    context = _model_context()
    user = _user()
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, context.chat_id): {}})
    monkeypatch.setattr(dsh_web, "_draft_materialization_locks", {})
    monkeypatch.setattr(dsh_web, "_ephemeral_draft_context", lambda *_args: context)

    async def resolve(*_args):
        return context

    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)

    async def exercise():
        entered = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def proxy(request, path, _user, **_kwargs):
            calls.append(request)
            if request == "first":
                entered.set()
                await release.wait()
            return request

        monkeypatch.setattr(dsh_web, "_proxy_http", proxy)
        first = asyncio.create_task(dsh_web.dsh_web_chat_proxy("first", context.chat_id, "api/session/create", user))
        await entered.wait()
        retry = asyncio.create_task(dsh_web.dsh_web_chat_proxy("retry", context.chat_id, "api/session/create", user))
        await asyncio.sleep(0)
        assert calls == ["first"]
        release.set()
        assert await asyncio.gather(first, retry) == ["first", "retry"]
        assert calls == ["first", "retry"]

    asyncio.run(exercise())


@pytest.mark.parametrize("mode_id", ["minimal", "standard", "research"])
def test_mode_switch_preserves_native_choices_but_applies_custom_template(monkeypatch, mode_id):
    from open_webui.utils.dsh_wire import remote_request

    context = _model_context()
    user = _user()
    user.settings = {"wangh": {"agent_modes": {
        "capability_defaults": {
            "minimal": {"fetch": False, "image": False},
            "standard": {"image": False, "subagents": False},
        },
        "items": {"research": {"base": "standard", "tools": ["read"]}},
    }}}
    wire_mode = "standard" if mode_id == "research" else mode_id
    request_body = json.dumps(remote_request("agentPreset.select", {
        "sessionId": context.harness_session_id, "agentPreset": mode_id,
    }, "mode-1")).encode()
    request = _surface_request(
        method="POST", headers={}, url=SimpleNamespace(query=""),
        body=lambda: asyncio.sleep(0, result=request_body),
    )
    target = dsh_web.DshProxyTarget(
        base_url="http://dsh.test", headers={}, connection={},
        policy_id="policy-a", context_id="default", direct=False,
    )
    calls = []
    persisted = []
    # Native mode selection has already retained this session's explicit image
    # choice. Personal defaults for future chats must not replace it.
    selected_tools = ["read", "generate_image"]

    class UpstreamResponse:
        status = 200
        headers = {"content-type": "application/json"}

        async def read(self):
            return json.dumps({"type": "server-response", "rpcId": "mode-1",
                               "result": {"ok": True, "value": wire_mode}}).encode()

        def release(self):
            return None

    class ProxySession:
        async def request(self, *_args, **_kwargs):
            return UpstreamResponse()

    async def target_rpc(_target, method, payload, *, rpc_id):
        calls.append(method)
        if method == "tool.list":
            return {"tools": [
                {"name": "read", "required": True, "enabled": True},
                {"name": "generate_image", "required": False, "enabled": True},
            ]}
        if method == "tool.select":
            selected_tools[:] = payload["tools"]
        return payload

    monkeypatch.setattr(dsh_web, "_resolve_target", lambda *_args, **_kwargs: asyncio.sleep(0, result=target))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", lambda: asyncio.sleep(0, result=ProxySession()))
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web.Agents, "set_session_agent_preset", lambda **kwargs: persisted.append(kwargs) or True)

    response = asyncio.run(dsh_web._proxy_http(
        request, "api/agentPresets/select", user, context=context,
    ))

    assert json.loads(response.body)["result"] == {"ok": True, "value": mode_id}
    assert persisted == [{"session_id": "agent-session-a", "user_id": "user-a",
                          "agent_preset": wire_mode, "agent_mode": mode_id}]
    assert selected_tools == (["read"] if mode_id == "research" else ["read", "generate_image"])
    assert calls == (["tool.select"] if mode_id == "research" else [])


def _llm_models_response(*, model_id="flash-alias", provider=None):
    provider = provider or dsh_web.managed_dsh_provider_name("flash-alias")
    return {
        "type": "server-response",
        "rpcId": "models-1",
        "result": {
            "ok": True,
            "value": {
                "groups": [
                    {
                        "id": provider,
                        "name": "DeepSeek",
                        "models": [
                            {
                                "id": model_id,
                                "name": "deepseek-v4-flash",
                                "description": "upstream description",
                                "inputModalities": ["text"],
                                "reasoning": {
                                    "efforts": [
                                        {"id": "off", "name": "Off"},
                                        {
                                            "id": "low",
                                            "name": "Low",
                                            "description": "provider supplied",
                                        },
                                        {"id": "high", "name": "High"},
                                        {"id": "max", "name": "Max"},
                                    ],
                                    "defaultEffort": "high",
                                },
                            }
                        ],
                    }
                ],
                "failures": [],
            },
        },
    }


def test_agent_preset_roster_exposes_built_in_and_current_users_custom_modes(
    monkeypatch,
):
    response = {
        "type": "server-response",
        "rpcId": "preset-list",
        "result": {
            "ok": True,
            "value": {
                "presets": [
                    {"id": "code", "trust": "system", "isDefault": False},
                    {"id": "minimal", "trust": "system", "isDefault": False},
                    {"id": "mine", "trust": "user", "isDefault": False},
                    {"id": "standard", "trust": "system", "isDefault": True},
                    {"id": "cordis", "trust": "system", "isDefault": False},
                ],
                "authorable": True,
                "hasDocument": True,
                "default": "standard",
            },
        },
    }

    user = SimpleNamespace(
        id="user-a",
        settings={
            "wangh": {
                "agent_modes": {
                    "default": "research",
                    "items": {
                        "research": {
                            "name": "Research",
                            "base": "minimal",
                            "skills": ["pdf-reader"],
                        }
                    },
                }
            }
        },
    )
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: None)

    rewritten = dsh_web._rewrite_agent_preset_roster(
        json.dumps(response).encode(), user
    )
    assert rewritten is not None
    value = json.loads(rewritten)["result"]["value"]

    assert [item["id"] for item in value["presets"]] == [
        "minimal",
        "standard",
        "research",
    ]
    assert value["presets"][2] == {
        "id": "research",
        "trust": "user",
        "isDefault": True,
        "name": "Research",
        "description": "基于 Chat 的自定义模式；可在首条消息前通过拓展调整能力。",
    }
    assert value["default"] == "research"
    assert value["authorable"] is True
    assert value["hasDocument"] is False
    assert all(
        item["id"] not in {"code", "cordis", "mine"} for item in value["presets"]
    )


def test_agent_preset_roster_uses_each_users_own_default_and_modes(monkeypatch):
    response = {
        "type": "server-response",
        "rpcId": "preset-list",
        "result": {
            "ok": True,
            "value": {
                "presets": [
                    {"id": "minimal", "trust": "system", "isDefault": False},
                    {"id": "standard", "trust": "system", "isDefault": False},
                    {"id": "cordis", "trust": "system", "isDefault": False},
                ],
                "authorable": False,
                "hasDocument": False,
                "default": "custom-default",
            },
        },
    }

    users = {
        "user-a": SimpleNamespace(
            id="user-a",
            settings={
                "wangh": {
                    "agent_modes": {
                        "default": "writing",
                        "items": {"writing": {"name": "Writing", "base": "minimal"}},
                    }
                }
            },
        ),
        "user-b": SimpleNamespace(
            id="user-b",
            settings={
                "wangh": {
                    "agent_modes": {
                        "default": "standard",
                        "items": {"release": {"name": "Release", "base": "standard"}},
                    }
                }
            },
        ),
    }
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda user_id: users[user_id])

    user_a = json.loads(
        dsh_web._rewrite_agent_preset_roster(
            json.dumps(response).encode(), users["user-a"]
        )
    )["result"]["value"]
    user_b = json.loads(
        dsh_web._rewrite_agent_preset_roster(
            json.dumps(response).encode(), users["user-b"]
        )
    )["result"]["value"]

    assert user_a["default"] == "writing"
    assert [item["id"] for item in user_a["presets"]] == [
        "minimal",
        "standard",
        "writing",
    ]
    assert user_b["default"] == "standard"
    assert [item["id"] for item in user_b["presets"]] == [
        "minimal",
        "standard",
        "release",
    ]


def test_custom_mode_create_default_and_remove_are_user_scoped(monkeypatch):
    documents = {
        "user-a": {"default": "standard", "items": {}},
        "user-b": {
            "default": "standard",
            "items": {"private": {"name": "Private", "base": "minimal"}},
        },
    }

    def current_user(user_id):
        return SimpleNamespace(
            id=user_id,
            settings={"wangh": {"agent_modes": documents[user_id]}},
        )

    def update(user_id, mutate):
        documents[user_id] = mutate(documents[user_id])
        return documents[user_id]

    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", current_user)
    monkeypatch.setattr(dsh_web.Users, "update_wangh_agent_modes_by_id", update)
    user = current_user("user-a")

    created = dsh_web._local_agent_mode_rpc(
        user,
        {
            "rpcId": "copy-1",
            "method": "agentPreset.copy",
            "payload": {
                "from": "minimal",
                "agentPreset": "daily-research",
                "name": "Daily Research",
            },
        },
    )
    assert json.loads(created.body)["result"] == {
        "ok": True,
        "value": {"agentPreset": "daily-research"},
    }
    assert documents["user-a"]["items"] == {
        "daily-research": {"name": "Daily Research", "base": "minimal"}
    }
    assert documents["user-b"]["items"] == {
        "private": {"name": "Private", "base": "minimal"}
    }

    made_default = dsh_web._local_agent_mode_rpc(
        user,
        {
            "rpcId": "default-1",
            "method": "settings.update",
            "payload": {
                "ns": "agent-presets",
                "patch": {"default": "daily-research"},
            },
        },
    )
    assert json.loads(made_default.body)["result"]["ok"] is True
    assert documents["user-a"]["default"] == "daily-research"

    removed = dsh_web._local_agent_mode_rpc(
        user,
        {
            "rpcId": "remove-1",
            "method": "agentPreset.remove",
            "payload": {"agentPreset": "daily-research"},
        },
    )
    assert json.loads(removed.body)["result"] == {"ok": True, "value": {}}
    assert documents["user-a"] == {"default": "minimal", "items": {}}


def test_custom_mode_saves_and_reapplies_skill_and_tool_selections(monkeypatch):
    document = {
        "default": "standard",
        "items": {
            "research": {
                "name": "Research",
                "base": "minimal",
                "skills": ["pdf-reader"],
                "tools": ["web_search"],
            }
        },
    }
    user = SimpleNamespace(id="user-a")

    def current_user(_user_id):
        return SimpleNamespace(
            id="user-a", settings={"wangh": {"agent_modes": document}}
        )

    def update(_user_id, mutate):
        nonlocal document
        document = mutate(document)
        return document

    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", current_user)
    monkeypatch.setattr(dsh_web.Users, "update_wangh_agent_modes_by_id", update)
    context = _model_context()
    context.session.context_state = {
        "agent_preset": "minimal",
        "agent_mode": "research",
    }

    dsh_web._save_agent_mode_selection(
        user, context, "skills", ["slides", "pdf-reader", "slides"]
    )
    dsh_web._save_agent_mode_selection(user, context, "tools", ["web_search", "bash"])
    assert document["items"]["research"]["skills"] == [
        "slides",
        "pdf-reader",
    ]
    assert document["items"]["research"]["tools"] == ["web_search", "bash"]

    calls = []

    async def target_rpc(_target, method, payload, *, rpc_id):
        calls.append((method, payload, rpc_id))
        return payload

    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    asyncio.run(
        dsh_web._apply_agent_mode_capabilities(
            SimpleNamespace(), user, context.harness_session_id, "research"
        )
    )
    assert [(method, payload) for method, payload, _rpc_id in calls] == [
        (
            "skill.select",
            {"sessionId": "dsh-a", "skills": ["slides", "pdf-reader"]},
        ),
        (
            "tool.select",
            {"sessionId": "dsh-a", "tools": ["web_search", "bash"]},
        ),
    ]


def test_fresh_chat_uses_native_preset_defaults_without_extra_rpcs(monkeypatch):
    async def target_rpc(*_args, **_kwargs):
        raise AssertionError("a fresh Chat session already uses native DSH defaults")

    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    asyncio.run(
        dsh_web._apply_agent_mode_capabilities(
            SimpleNamespace(), _user(), _model_context().harness_session_id, "minimal"
        )
    )


def test_fresh_work_uses_the_native_standard_catalog_without_extra_rpcs(monkeypatch):
    async def target_rpc(*_args, **_kwargs):
        raise AssertionError(
            "a fresh Work session already starts with the native catalog"
        )

    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    asyncio.run(
        dsh_web._apply_agent_mode_capabilities(
            SimpleNamespace(), _user(), _model_context().harness_session_id, "standard"
        )
    )


@pytest.mark.parametrize("mode_id", ["minimal", "standard"])
def test_builtin_mode_switch_leaves_capability_defaults_to_native_dsh(
    monkeypatch, mode_id
):
    calls = []

    async def target_rpc(_target, method, payload, *, rpc_id):
        calls.append((method, payload, rpc_id))
        if method == "skill.list":
            return {"skills": [{"name": "pdf-reader"}, {"name": "slides"}]}
        if method == "tool.list":
            return {"tools": [{"name": "bash"}, {"name": "web_search"}]}
        return payload

    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    asyncio.run(
        dsh_web._apply_agent_mode_capabilities(
            SimpleNamespace(), _user(), _model_context().harness_session_id, mode_id
        )
    )

    assert calls == []


@pytest.mark.parametrize(
    ("mode_id", "base"),
    [("chat-copy", "minimal"), ("work-copy", "standard")],
)
def test_new_custom_mode_inherits_native_base_defaults(monkeypatch, mode_id, base):
    user = SimpleNamespace(
        id="user-a",
        settings={
            "wangh": {
                "agent_modes": {
                    "default": mode_id,
                    "items": {mode_id: {"name": "Copy", "base": base}},
                }
            }
        },
    )
    calls = []

    async def target_rpc(_target, method, payload, *, rpc_id):
        calls.append((method, payload, rpc_id))
        return payload

    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    asyncio.run(
        dsh_web._apply_agent_mode_capabilities(
            SimpleNamespace(), user, _model_context().harness_session_id, mode_id
        )
    )

    assert calls == []


def test_llm_models_default_matches_the_public_group_for_an_embedded_session(monkeypatch):
    model = {
        "id": "flash-alias", "name": "My Flash", "urlIdx": 1,
        "api_type": "responses", "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
        "info": {"meta": {"description": "Fast coding model"}},
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    body = dsh_web._project_llm_models_response(
        json.dumps(_llm_models_response()).encode(), request, _user(), _model_context()
    )
    value = json.loads(body)["result"]["value"]
    selected = value["default"]
    group = next(group for group in value["groups"] if group["id"] == selected["provider"])
    displayed = next(model for model in group["models"] if model["id"] == selected["model"])
    assert displayed["name"] == "My Flash"
    assert displayed["description"] == "Fast coding model"
    assert selected["provider"] == "wanglab-group-default"


def test_llm_models_preserves_dsh_reasoning_modalities_and_order(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "我的 DeepSeek Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
        "info": {"meta": {"description": "模型页描述"}},
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)

    body = dsh_web._project_llm_models_response(
        json.dumps(_llm_models_response()).encode(), request, _user()
    )
    value = json.loads(body)["result"]["value"]
    displayed = value["groups"][0]["models"][0]

    assert displayed["id"] == "flash-alias"
    assert displayed["name"] == "我的 DeepSeek Flash"
    assert displayed["description"] == "模型页描述"
    assert "iconUrl" not in displayed
    assert value["groups"][0]["iconUrl"].endswith("name=Default")
    assert displayed["inputModalities"] == ["text"]
    assert [item["id"] for item in displayed["reasoning"]["efforts"]] == [
        "off",
        "low",
        "high",
        "max",
    ]
    assert displayed["reasoning"]["efforts"][1]["description"] == "provider supplied"
    assert displayed["reasoning"]["defaultEffort"] == "high"


def test_llm_models_does_not_invent_reasoning_from_model_page_fields(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
        "thinking_modes": ["instant", "deep"],
        "thinking_default": "instant",
        "reasoningEfforts": {"instant": "instant", "deep": "deep"},
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    raw = _llm_models_response()
    del raw["result"]["value"]["groups"][0]["models"][0]["reasoning"]

    displayed = json.loads(
        dsh_web._project_llm_models_response(json.dumps(raw).encode(), request, _user())
    )["result"]["value"]["groups"][0]["models"][0]

    assert "reasoning" not in displayed
    assert "thinking_modes" not in displayed
    assert "thinking_default" not in displayed
    assert "reasoningEfforts" not in displayed


def test_drawing_model_projects_declared_outputs_from_its_managed_adapter():
    model = {
        "id": "drawing",
        "name": "Image creator",
        "info": {"meta": {"capabilities": {"is_image_model": True, "vision": True}}},
    }

    assert dsh_web._project_model_groups([], {"drawing": model}) == []
    groups = dsh_web._project_model_groups([{
        "id": dsh_web.managed_dsh_provider_name("drawing"),
        "name": "Drawing route", "models": [{"id": "drawing", "name": "Image creator"}],
    }], {"drawing": model})

    assert len(groups) == 1
    assert groups[0]["name"] == "Image"
    assert groups[0]["models"] == [{
        "id": "drawing",
        "name": "Image creator",
        "tags": ["Image"],
        "groupLabel": "Image",
        "isImageModel": True,
        "imageGeneration": {
            "resolutions": ["1K"],
            "aspectRatios": ["auto", "1:1", "3:2", "2:3", "4:3", "3:4", "16:9", "9:16"],
        },
        "inputModalities": ["text", "image"],
        "outputModalities": ["image"],
        "price": {"mode": "unavailable"},
        "webToolDefaults": {"fetch": True},
    }]


def test_doubao_chat_projection_replaces_legacy_video_group():
    model = {
        "id": "doubao-seed-2.1-pro",
        "name": "Doubao Seed 2.1 Pro",
        "api_type": "openai",
        "catalogProvider": "doubao",
        "catalogModelId": "doubao-seed-2.1-pro",
        "info": {"meta": {"tags": [{"name": "Video"}]}},
    }

    displayed = dsh_web._project_model_page_display(
        "doubao-seed-2.1-pro", model, {}, model_groups=[{"name": "豆包"}]
    )

    assert displayed["groupLabel"] == "ByteDance"
    assert displayed["tags"] == ["ByteDance"]


@pytest.mark.parametrize("vision,expected", [(True, ["text", "image"]), (False, ["text"])])
def test_directory_and_runtime_catalog_use_the_same_declared_input_modalities(vision, expected):
    model = {
        "id": "vision-alias",
        "api_type": "responses",
        "info": {"meta": {"capabilities": {"vision": vision}}},
    }
    displayed = dsh_web._project_model_page_display(
        "vision-alias", model, {"inputModalities": ["text", "image"]}
    )
    profile = dsh_web._managed_catalog_profile("vision-alias", model)

    assert displayed["inputModalities"] == expected
    assert profile["models"][0]["input"] == expected


@pytest.mark.parametrize("video,output_text,image_output", [
    (True, True, False), (False, False, True), (True, True, True),
])
def test_model_page_hides_video_and_preserves_supported_outputs(video, output_text, image_output):
    model = {
        "id": "managed-model", "api_type": "responses",
        "info": {"meta": {"capabilities": {
            "text": True, "vision": True, "video": video,
            "output_text": output_text, "is_image_model": image_output,
        }}},
    }
    displayed = dsh_web._project_model_page_display("managed-model", model, {})
    assert displayed["inputModalities"] == ["text", "image"]
    assert displayed["outputModalities"] == (["text"] if output_text else []) + (["image"] if image_output else [])
    # The selector and request adapter advertise the same supported inputs.
    assert dsh_web._managed_catalog_profile("managed-model", model)["models"][0]["input"] == ["text", "image"]


def test_image_models_accept_text_prompts_despite_legacy_text_flag():
    model = {
        "id": "drawing",
        "info": {"meta": {"capabilities": {
            "text": False, "vision": True, "video": True,
            "output_text": False, "is_image_model": True,
        }}},
    }
    displayed = dsh_web._project_model_page_display("drawing", model, {})
    assert displayed["inputModalities"] == ["text", "image"]
    assert displayed["outputModalities"] == ["image"]


@pytest.mark.parametrize("output_text", [True, False])
def test_model_page_output_choice_overrides_provider_capabilities(output_text):
    model = {
        "id": "managed-model",
        "capabilities": {"output_text": not output_text},
        "info": {"meta": {"capabilities": {
            "output_text": output_text, "is_image_model": True,
        }}},
    }

    displayed = dsh_web._project_model_page_display("managed-model", model, {})

    assert displayed["outputModalities"] == (["text"] if output_text else []) + ["image"]


def test_llm_models_prefers_managed_route_capabilities_over_native_alias(
    monkeypatch,
):
    """A duplicate native catalog entry must not reintroduce unsupported levels."""

    model = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({model["id"]: model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    managed_provider = dsh_web.managed_dsh_provider_name(model["id"])
    native = {
        "id": "deepseek",
        "name": "DeepSeek native",
        "models": [
            {
                "id": "deepseek-v4-flash",
                "reasoning": {
                    "efforts": [
                        {"id": "off"},
                        {"id": "low"},
                        {"id": "high"},
                    ],
                    "defaultEffort": "low",
                },
            }
        ],
    }
    managed = {
        "id": managed_provider,
        "name": "WangH managed",
        "models": [
            {
                "id": model["id"],
                "reasoning": {
                    "efforts": [
                        {"id": "off"},
                        {"id": "high"},
                        {"id": "max"},
                    ],
                    "defaultEffort": "high",
                },
            }
        ],
    }
    raw = {
        "type": "server-response",
        "rpcId": "duplicate-capabilities",
        "result": {
            "ok": True,
            "value": {"groups": [native, managed], "failures": []},
        },
    }

    value = json.loads(
        dsh_web._project_llm_models_response(json.dumps(raw).encode(), request, _user())
    )["result"]["value"]
    displayed = value["groups"][0]["models"][0]

    assert [item["id"] for item in displayed["reasoning"]["efforts"]] == [
        "off",
        "high",
        "max",
    ]
    assert displayed["reasoning"]["defaultEffort"] == "high"


@pytest.mark.parametrize(
    "native_session_id,initialized_model_id,selects_model",
    [
        (None, None, False),
        ("another-session", "previous-model", False),
        ("dsh-a", "previous-model", True),
        ("dsh-a", "flash-alias", False),
    ],
)
def test_model_catalog_reapplies_selection_only_after_native_session_create(
    monkeypatch, native_session_id, initialized_model_id, selects_model
):
    context = _model_context()
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
    }
    request = _request({"flash-alias": model})
    request.method = "POST"
    request.headers = {}
    request.url = SimpleNamespace(query="")
    request_body = json.dumps(
        {
            "type": "client-request",
            "rpcId": "models-1",
            "method": "session/modelCatalog",
            "payload": {"args": {}},
        }
    ).encode()
    request.body = lambda: asyncio.sleep(0, result=request_body)
    target = dsh_web.DshProxyTarget(
        base_url="http://dsh.test",
        headers={},
        connection={},
        policy_id="policy-a",
        context_id="default",
        direct=False,
    )
    upstream_body = json.dumps(_llm_models_response()).encode()
    selected = []

    class UpstreamResponse:
        status = 200
        headers = {"content-type": "application/json"}

        async def read(self):
            return upstream_body

        def release(self):
            return None

    class ProxySession:
        async def request(self, *_args, **_kwargs):
            return UpstreamResponse()

    async def ensure_catalog(*_args, **_kwargs):
        return target

    async def get_proxy_session():
        return ProxySession()

    async def select_initial(*args):
        selected.append(args)

    monkeypatch.setattr(
        dsh_web,
        "_draft_contexts",
        {
            ("user-a", context.chat_id): {
                "native_harness_session_id": native_session_id,
                "initialized_model_id": initialized_model_id,
                "model_id": "flash-alias",
            }
        },
    )
    monkeypatch.setattr(dsh_web, "_ensure_model_catalog", ensure_catalog)
    monkeypatch.setattr(dsh_web, "_get_proxy_session", get_proxy_session)
    monkeypatch.setattr(dsh_web, "_select_initial_context_model", select_initial)
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    user = _user()

    response = asyncio.run(
        dsh_web._proxy_http(
            request, "api/session/modelCatalog", user, context=context
        )
    )

    assert selected == ([(target, request, user, context)] if selects_model else [])
    assert response.status_code == 200
    result = json.loads(response.body)["result"]
    assert result["ok"] is True
    assert [
        item["id"]
        for group in result["value"]["groups"]
        for item in group["models"]
    ] == ["flash-alias"]


def test_session_models_preserves_resolved_default_and_directory(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    response = _llm_models_response()
    response["result"]["value"].update(
        {
            "current": {
                "provider": "deepseek-official",
                "model": "deepseek-v4-flash",
                "reasoningEffort": "high",
            },
            "routable": True,
        }
    )

    value = json.loads(
        dsh_web._project_session_model_state_response(
            json.dumps(response).encode(), request, _user()
        )
    )["result"]["value"]

    assert value["current"] == {
        "provider": dsh_web._public_dsh_group_name("flash-alias", model),
        "model": "flash-alias",
        "reasoningEffort": "high",
    }
    assert value["routable"] is True
    assert len(value["groups"]) == 1
    assert value["groups"][0]["id"] == dsh_web._public_dsh_group_name(
        "flash-alias", model
    )
    assert [item["id"] for item in value["groups"][0]["models"]] == ["flash-alias"]
    displayed = value["groups"][0]["models"][0]
    assert displayed["reasoning"]["defaultEffort"] == "high"
    assert "preferredReasoningEffort" not in displayed
    assert value["failures"] == []


def test_session_models_projects_saved_effort_for_the_exact_user_model(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    user = SimpleNamespace(
        id="user-a",
        role="user",
        settings={"wangh": {"reasoning_efforts": {"flash-alias": "low"}}},
    )
    response = _llm_models_response()
    response["result"]["value"].update(
        {
            "current": {
                "provider": "deepseek-official",
                "model": "deepseek-v4-flash",
                "reasoningEffort": "low",
            },
            "routable": True,
        }
    )

    value = json.loads(
        dsh_web._project_session_model_state_response(
            json.dumps(response).encode(), request, user
        )
    )["result"]["value"]

    assert value["current"]["reasoningEffort"] == "low"
    assert value["groups"][0]["models"][0]["preferredReasoningEffort"] == "low"


def test_model_page_visibility_is_the_local_filter(monkeypatch):
    models = {
        "visible": {
            "id": "visible",
            "name": "Visible",
            "urlIdx": 1,
            "api_type": "responses",
        },
        "hidden": {
            "id": "hidden",
            "name": "Hidden",
            "urlIdx": 1,
            "api_type": "responses",
            "hidden": True,
        },
        "chatgpt-4o": {
            "id": "chatgpt-4o",
            "name": "ChatGPT 4o",
            "urlIdx": 1,
            "api_type": "responses",
        },
    }
    request = _request(models)
    monkeypatch.setattr(
        dsh_web, "_load_authorized_model", lambda *_args, **_kwargs: models[_args[-1]]
    )

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["visible", "chatgpt-4o"]


def test_model_directory_batches_access_and_reuses_one_request_cache(monkeypatch):
    models = {
        model_id: {
            "id": model_id,
            "name": model_id.title(),
            "urlIdx": 1,
            "api_type": "responses",
        }
        for model_id in ("visible-a", "hidden", "visible-b")
    }
    request = _request(models)
    calls = []

    def filter_models(candidates, user):
        calls.append(([item["id"] for item in candidates], user.id))
        return [item for item in candidates if item["id"] != "hidden"]

    monkeypatch.setattr(dsh_web, "get_filtered_models", filter_models)
    monkeypatch.setattr(
        dsh_web,
        "_load_authorized_model",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("directory authorization must not query one model at a time")
        ),
    )

    first = dsh_web._authorized_model_catalog(request, _user())
    second = dsh_web._authorized_model_catalog(request, _user())

    assert list(first) == ["visible-a", "visible-b"]
    assert second is first
    assert calls == [(["visible-a", "hidden", "visible-b"], "user-a")]


def test_model_directory_falls_back_to_durable_rows_before_provider_discovery(
    monkeypatch,
):
    class PersistedRow:
        id = "Claude sonnet 4.6"
        name = "Claude sonnet 4.6"
        base_model_id = None
        is_active = True

        def model_dump(self):
            return {
                "id": self.id,
                "user_id": "catalog-owner",
                "base_model_id": self.base_model_id,
                "name": self.name,
                "meta": {"tags": [{"name": "Claude"}]},
                "params": {},
                "price": None,
                "is_active": self.is_active,
                "updated_at": 1,
                "created_at": 1,
            }

    request = _request(
        {},
        connections={
            1: {
                "enable": True,
                "api_type": "anthropic",
                "model_ids": ["Claude sonnet 4.6;claude-sonnet-4-6"],
            }
        },
    )
    monkeypatch.setattr(dsh_web.Models, "get_all_models", lambda: [PersistedRow()])

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["Claude sonnet 4.6"]
    assert authorized["Claude sonnet 4.6"]["urlIdx"] == 1
    assert authorized["Claude sonnet 4.6"]["catalogModelId"] == "claude-sonnet-4-6"


def test_model_directory_merges_configured_admin_row_missing_from_warm_state(
    monkeypatch,
):
    class PersistedRow:
        id = "Deepseek v4 flash"
        name = "Deepseek v4 flash"
        base_model_id = None
        is_active = True

        def model_dump(self):
            return {
                "id": self.id,
                "user_id": "catalog-owner",
                "base_model_id": None,
                "name": self.name,
                "meta": {"tags": [{"name": "DeepSeek"}]},
                "params": {},
                "price": None,
                "is_active": True,
                "updated_at": 1,
                "created_at": 1,
            }

    request = _request(
        {
            "visible": {
                "id": "visible",
                "name": "Visible",
                "urlIdx": 1,
                "api_type": "responses",
            }
        },
        connections={
            1: {
                "enable": True,
                "api_type": "responses",
                "models": {"visible": {"name": "Visible"}},
            },
            2: {
                "enable": True,
                "api_type": "openai",
                "models": {
                    "deepseek-v4-flash": {
                        "name": "Deepseek v4 flash",
                        "catalogProvider": "deepseek",
                    }
                },
            },
        },
    )
    calls = []

    def load_rows():
        calls.append("get_all_models")
        return [*_persisted_catalog_rows, PersistedRow()]

    monkeypatch.setattr(dsh_web.Models, "get_all_models", load_rows)

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert calls == ["get_all_models"]
    assert list(authorized) == ["visible", "Deepseek v4 flash"]
    assert authorized["Deepseek v4 flash"]["catalogModelId"] == "deepseek-v4-flash"
    assert authorized["Deepseek v4 flash"]["api_type"] == "openai"
    assert "protocol" not in authorized["Deepseek v4 flash"]


def test_model_directory_parses_each_connection_once(monkeypatch):
    models = {
        model_id: {
            "id": model_id,
            "name": model_id,
            "urlIdx": 1,
            "api_type": "responses",
        }
        for model_id in ("model-a", "model-b", "model-c")
    }
    request = _request(
        models,
        connections={
            1: {
                "enable": True,
                "api_type": "responses",
                "model_ids": [
                    "model-a;upstream-a",
                    "model-b;upstream-b",
                    "model-c;upstream-c",
                ],
            }
        },
    )
    real_parser = dsh_web.build_connection_model_entries
    calls = []

    def parse_once(connection):
        calls.append(connection)
        return real_parser(connection)

    monkeypatch.setattr(dsh_web, "build_connection_model_entries", parse_once)

    assert list(dsh_web._managed_model_catalog(request)) == [
        "model-a",
        "model-b",
        "model-c",
    ]
    assert dsh_web._managed_model_catalog(request) is getattr(
        request.state, "_wangh_managed_model_catalog"
    )
    assert len(calls) == 1


def test_model_directory_coalesces_threaded_fills_and_serializes_invalidation(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    request = _request({"model-a": {"id": "model-a", "api_type": "responses"}})
    requests = [SimpleNamespace(app=request.app, state=SimpleNamespace()) for _ in range(4)]
    monkeypatch.setattr(dsh_web, "_managed_model_catalog_cache", None)
    entered, release = threading.Event(), threading.Event()
    reads = []

    def model_rows():
        reads.append(True)
        entered.set()
        assert release.wait(2)
        return list(_persisted_catalog_rows)

    monkeypatch.setattr(dsh_web.Models, "get_all_models", model_rows)
    with ThreadPoolExecutor(max_workers=4) as workers:
        catalogs = [workers.submit(dsh_web._managed_model_catalog, current) for current in requests]
        assert entered.wait(2)
        release.set()
        results = [future.result(timeout=2) for future in catalogs]
        assert len(reads) == 1
        assert all(catalog is results[0] for catalog in results)

        # Invalidation and a refill use this same short-lived catalog boundary.
        release.clear()
        entered.clear()
        dsh_web.invalidate_managed_model_catalog_cache()
        fresh = SimpleNamespace(app=request.app, state=SimpleNamespace())
        filling = workers.submit(dsh_web._managed_model_catalog, fresh)
        assert entered.wait(2)
        invalidating = workers.submit(dsh_web.invalidate_managed_model_catalog_cache)
        release.set()
        filling.result(timeout=2)
        invalidating.result(timeout=2)
    assert dsh_web._managed_model_catalog_cache is None


def test_model_directory_excludes_upstream_rows_without_an_admin_record(monkeypatch):
    models = {
        "managed": {
            "id": "managed",
            "name": "Managed",
            "urlIdx": 1,
            "api_type": "responses",
        },
        "discovered-only": {
            "id": "discovered-only",
            "name": "Discovered only",
            "urlIdx": 1,
            "api_type": "responses",
            "info": {"id": "another-model"},
        },
    }
    request = _request(models)
    monkeypatch.setattr(
        dsh_web, "_load_authorized_model", lambda *_args: models[_args[-1]]
    )

    assert list(dsh_web._authorized_model_catalog(request, _user())) == ["managed"]


def test_duplicate_generic_deepseek_alias_is_removed(monkeypatch):
    precise = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "urlIdx": 1,
        "api_type": "anthropic",
        "catalogModelId": "deepseek-v4-flash",
        "provider_family": "deepseek",
        "preset": True,
        "info": {"meta": {"tags": [{"name": "China"}]}},
    }
    generic = {
        **precise,
        "id": "Deepseek",
        "name": "Deepseek",
        "preset": True,
    }
    request = _request(
        {precise["id"]: precise, generic["id"]: generic},
        connections={1: {"enable": True, "api_type": "anthropic"}},
    )
    monkeypatch.setattr(
        dsh_web,
        "_load_authorized_model",
        lambda _request, _user, model_id: {
            precise["id"]: precise,
            generic["id"]: generic,
        }[model_id],
    )

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["Deepseek v4 flash"]


def test_model_directory_groups_models_by_admin_tag(monkeypatch):
    claude_a = {
        "id": "claude-a",
        "name": "Claude A",
        "urlIdx": 1,
        "api_type": "anthropic",
        "catalogModelId": "claude-a",
        "provider_family": "claude",
        "info": {"meta": {"tags": [{"name": "Claude"}]}},
    }
    claude_b = {
        **claude_a,
        "id": "claude-b",
        "name": "Claude B",
        "catalogModelId": "claude-b",
        # Keep each administrator row's nested metadata independent.  A
        # shallow copy would let the catalog normalizer overwrite claude-a's
        # ``info.id`` while processing claude-b.
        "info": {"meta": {"tags": [{"name": "Claude"}]}},
    }
    models = {item["id"]: item for item in (claude_a, claude_b)}
    request = _request(
        models, connections={1: {"enable": True, "api_type": "anthropic"}}
    )
    monkeypatch.setattr(
        dsh_web,
        "_load_authorized_model",
        lambda _request, _user, model_id: models[model_id],
    )
    assert list(dsh_web._authorized_model_catalog(request, _user())) == [
        "claude-a",
        "claude-b",
    ]
    raw = {
        "type": "server-response",
        "rpcId": "group-test",
        "result": {
            "ok": True,
            "value": {
                "groups": [
                    {
                        "id": dsh_web.managed_dsh_provider_name("claude-a"),
                        "models": [{"id": "claude-a", "name": "claude-a"}],
                    },
                    {
                        "id": dsh_web.managed_dsh_provider_name("claude-b"),
                        "models": [{"id": "claude-b", "name": "claude-b"}],
                    },
                ],
                "failures": [],
            },
        },
    }

    value = json.loads(
        dsh_web._project_llm_models_response(json.dumps(raw).encode(), request, _user())
    )["result"]["value"]

    assert len(value["groups"]) == 1
    assert value["groups"][0]["label"] == "Claude"
    assert [model["id"] for model in value["groups"][0]["models"]] == [
        "claude-a",
        "claude-b",
    ]


def test_model_directory_applies_group_order_and_keeps_unicode_groups_distinct():
    models = {
        model_id: {
            "id": model_id,
            "name": model_id,
            "info": {"meta": {"tags": [{"name": group}]}},
        }
        for model_id, group in (
            ("text-a", "中文"),
            ("text-b", "中文"),
            ("other", "研究"),
        )
    }
    raw = [
        {
            "id": dsh_web.managed_dsh_provider_name(model_id),
            "models": [{"id": model_id, "name": model_id}],
        }
        for model_id in models
    ]
    groups = dsh_web._project_model_groups(
        raw,
        models,
        model_groups=[{"name": "研究"}, {"name": "中文"}],
        model_order=["text-b", "text-a", "other"],
    )
    assert [group["label"] for group in groups] == ["研究", "中文"]
    assert groups[0]["id"] != groups[1]["id"]
    assert [model["id"] for model in groups[1]["models"]] == ["text-b", "text-a"]
    assert groups[1]["iconUrl"].startswith("/api/v1/models/group/profile/image?")
    assert all("iconUrl" not in model for model in groups[1]["models"])


def test_model_directory_requires_an_enabled_connection(monkeypatch):
    models = {
        "enabled": {
            "id": "enabled",
            "name": "Enabled",
            "urlIdx": 1,
            "api_type": "anthropic",
        },
        "disabled": {
            "id": "disabled",
            "name": "Disabled",
            "urlIdx": 2,
            "api_type": "responses",
        },
        "orphan": {
            "id": "orphan",
            "name": "Orphan",
            "api_type": "responses",
        },
        "unknown-index": {
            "id": "unknown-index",
            "name": "Unknown",
            "urlIdx": 8,
            "api_type": "responses",
        },
    }
    request = _request(
        models,
        connections={
            1: {"enable": True, "api_type": "anthropic"},
            2: {"enable": False, "api_type": "responses"},
        },
    )
    monkeypatch.setattr(
        dsh_web,
        "_load_authorized_model",
        lambda *_args, **_kwargs: models[_args[-1]],
    )

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["enabled"]
    assert authorized["enabled"]["api_type"] == "anthropic"


def test_model_directory_recovers_connection_for_legacy_admin_alias(monkeypatch):
    model = {
        "id": "Claude sonnet 4.6",
        "name": "Claude sonnet 4.6",
        "info": {"id": "Claude sonnet 4.6"},
        # Older persisted rows did not retain the provider annotation.
    }
    request = _request(
        {model["id"]: model},
        connections={
            1: {
                "enable": True,
                "api_type": "anthropic",
                "model_ids": ["Claude sonnet 4.6;claude-sonnet-4-6"],
            }
        },
    )
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["Claude sonnet 4.6"]
    assert authorized["Claude sonnet 4.6"]["urlIdx"] == 1
    assert authorized["Claude sonnet 4.6"]["api_type"] == "anthropic"
    assert authorized["Claude sonnet 4.6"]["catalogModelId"] == "claude-sonnet-4-6"


def test_model_directory_rebinds_stale_index_after_protocol_split(monkeypatch):
    model = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "urlIdx": 1,
        "info": {"id": "Deepseek v4 flash"},
    }
    request = _request(
        {model["id"]: model},
        connections={
            1: {
                "enable": True,
                "api_type": "anthropic",
                "model_ids": ["Claude opus 4.8;claude-opus-4-8"],
            },
            4: {
                "enable": True,
                "api_type": "openai",
                "models": [
                    {
                        "id": "deepseek-v4-flash",
                        "name": "Deepseek v4 flash",
                        "provider_family": "deepseek",
                        "catalogProvider": "deepseek",
                    }
                ],
            },
        },
    )
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert authorized[model["id"]]["urlIdx"] == 4
    assert authorized[model["id"]]["api_type"] == "openai"
    assert authorized[model["id"]]["catalogModelId"] == "deepseek-v4-flash"
    assert dsh_web.protocol_for_model(authorized[model["id"]]) == "openai-completions"


def test_selection_maps_model_page_alias_and_leaves_effort_opaque(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    envelope = {
        "type": "client-request",
        "rpcId": "select-1",
        "method": "session.selectModel",
        "payload": {
            "sessionId": "dsh-a",
            "provider": "deepseek-official",
            "model": "flash-alias",
            "reasoningEffort": "adapter-owned-v9",
        },
    }

    normalized, match = dsh_web._normalize_session_model_selection(
        envelope, request, _user()
    )

    assert match is not None
    assert match[0] == "flash-alias"
    assert match[1]["id"] == model["id"]
    assert normalized["payload"] == {
        "sessionId": "dsh-a",
        "provider": dsh_web.managed_dsh_provider_name("flash-alias"),
        "model": "flash-alias",
        "reasoningEffort": "adapter-owned-v9",
    }


def test_selection_switch_leaves_dsh_validated_target_effort_opaque(monkeypatch):
    current = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
    }
    target = {
        "id": "managed-gpt",
        "name": "GPT",
        "urlIdx": 1,
        "api_type": "responses",
    }
    request = _request({current["id"]: current, target["id"]: target})
    context = _model_context()
    user = SimpleNamespace(
        id="user-a",
        settings={"wangh": {"reasoning_efforts": {"managed-gpt": "high"}}},
    )
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: user)
    envelope = {
        "type": "client-request",
        "rpcId": "select-switch",
        "method": "session.selectModel",
        "payload": {
            "sessionId": "dsh-a",
            "provider": "models",
            "model": "managed-gpt",
            "reasoningEffort": "low",
        },
    }

    normalized, match = dsh_web._normalize_session_model_selection(
        envelope, request, user, context
    )

    assert match is not None
    assert match[0] == "managed-gpt"
    assert match[1]["id"] == target["id"]
    assert normalized["payload"]["reasoningEffort"] == "low"


def test_selection_switch_keeps_an_absent_target_effort_absent(
    monkeypatch,
):
    current = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
    }
    target = {
        "id": "managed-gpt",
        "name": "GPT",
        "urlIdx": 1,
        "api_type": "responses",
    }
    request = _request({current["id"]: current, target["id"]: target})
    context = _model_context()
    user = SimpleNamespace(id="user-a", settings={"wangh": {}})
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: user)
    envelope = {
        "type": "client-request",
        "rpcId": "select-switch-no-memory",
        "method": "session.selectModel",
        "payload": {
            "sessionId": "dsh-a",
            "provider": "models",
            "model": "managed-gpt",
        },
    }

    normalized, match = dsh_web._normalize_session_model_selection(
        envelope, request, user, context
    )

    assert match is not None
    assert match[0] == "managed-gpt"
    assert match[1]["id"] == target["id"]
    assert "reasoningEffort" not in normalized["payload"]


def test_managed_profile_uses_connection_wire_and_never_declares_reasoning():
    profile = dsh_web._managed_catalog_profile(
        "flash-alias",
        {
            "id": "flash-alias",
            "name": "Flash",
            "api_type": "anthropic",
            "catalogProvider": "deepseek-official",
            "catalogModelId": "deepseek-v4-flash",
            "thinking_modes": ["off", "high"],
            "reasoningEfforts": {"high": "high"},
        },
    )

    assert profile["api"] == "anthropic-messages"
    assert profile["catalogProvider"] == "deepseek"
    assert profile["models"] == [
        {
            "id": "flash-alias",
            "name": "Flash",
            "catalogModelId": "deepseek-v4-flash",
            "requestModelId": "deepseek-v4-flash",
        }
    ]
    assert "reasoning" not in profile
    assert "reasoningEfforts" not in profile
    assert "reasoningEfforts" not in profile["models"][0]


@pytest.mark.parametrize("family,provider", [("kimi", "moonshotai"), ("glm", "zai")])
def test_managed_completions_profile_uses_the_declared_family_catalog(family, provider):
    profile = dsh_web._managed_catalog_profile(
        "managed-alias",
        {"api_type": "openai", "provider_family": family, "catalogModelId": "upstream-id"},
    )
    assert profile["api"] == "openai-completions"
    assert profile["catalogProvider"] == provider
    assert profile["models"][0]["catalogModelId"] == "upstream-id"


@pytest.mark.parametrize(
    "metadata,provider,native_id",
    [
        ({"info": {"meta": {"dsh": {"catalog_provider": " GPT ", "catalog_model_id": "gpt-6.1-sol"}}}}, "openai", "gpt-6.1-sol"),
        ({"meta": {"providerFamily": "kimi", "base_model_id": "kimi-k2.5"}}, "moonshotai", "kimi-k2.5"),
        ({"config": {"provider_family": "responses", "catalog_model_id": "gpt-6.1-sol"}}, "openai", "gpt-6.1-sol"),
        ({"dshProfile": {"catalogProvider": "DeepSeek_AI", "catalogModelId": "deepseek-v4-flash"}}, "deepseek", "deepseek-v4-flash"),
        ({"catalogProvider": "google", "catalogModelId": "root-model", "info": {"meta": {"catalogModelId": "nested-model"}}}, "google", "root-model"),
        ({"openai": {"catalogProvider": "z-ai", "catalog_model_id": "glm-5"}}, "zai", "glm-5"),
    ],
)
def test_directory_dispatch_and_relay_share_catalog_identity(metadata, provider, native_id):
    from open_webui.routers import agents as agents_router
    from open_webui.utils import harness_runtime

    model = {"id": "managed-alias", "api_type": "openai", **metadata}
    profile = dsh_web._managed_catalog_profile("managed-alias", model)
    assert profile["catalogProvider"] == provider
    assert profile["models"][0]["requestModelId"] == native_id
    assert profile["models"][0]["catalogModelId"] == native_id
    assert harness_runtime._catalog_provider_for_model(model) == provider
    assert harness_runtime._catalog_model_id(model, "managed-alias") == native_id
    assert agents_router._relay_catalog_model_id(model, "managed-alias") == native_id
    assert dsh_web._dsh_model_matches(provider, native_id, "managed-alias", model)
    assert dsh_web._model_catalog_identity("managed-alias", model)[1] == native_id


def test_image_directory_identity_does_not_enable_text_catalog_inheritance():
    model = {
        "id": "gpt-image-2.5", "catalogProvider": "GPT",
        "info": {"meta": {"capabilities": {"is_image_model": True}}},
    }
    assert dsh_web._dsh_catalog_provider(model) == "openai"
    assert dsh_web._pi_ai_catalog_provider(model) is None


def test_managed_profile_keeps_explicit_context_window_exact():
    profile = dsh_web._managed_catalog_profile(
        "deepseek-v4-flash",
        {
            "id": "deepseek-v4-flash",
            "api_type": "openai",
            "catalogProvider": "deepseek",
            "contextWindow": 1_000_000,
        },
    )

    assert profile["models"][0]["contextWindow"] == 1_000_000


def test_managed_profile_keeps_explicit_output_limit():
    profile = dsh_web._managed_catalog_profile(
        "gpt-5.6",
        {
            "id": "gpt-5.6",
            "api_type": "responses",
            "catalogProvider": "openai",
            "maxTokens": 128_000,
        },
    )

    assert profile["models"][0]["maxTokens"] == 128_000


def test_shared_catalog_sync_never_unsets_a_model_hidden_from_one_user(monkeypatch):
    models = {
        "alpha": {"id": "alpha", "name": "Alpha", "api_type": "responses"},
        "beta": {"id": "beta", "name": "Beta", "api_type": "responses"},
        "drawing": {"id": "drawing", "info": {"meta": {"capabilities": {"is_image_model": True}}}},
    }
    target = dsh_web.DshProxyTarget(
        base_url="http://dsh-worker-1:8000/agent",
        headers={},
        connection={},
        policy_id="shared-dsh",
        context_id="default",
        direct=False,
    )
    beta_provider = dsh_web.managed_dsh_provider_name("beta")
    stale_provider = dsh_web.managed_dsh_provider_name("stale")
    observed = []

    async def target_rpc(_target, method, payload, *, rpc_id):
        observed.append((method, payload, rpc_id))
        if method == "settings.describe":
            return {
                "namespaces": [
                    {
                        "ns": "llm-pi-ai",
                        "revision": 7,
                        "value": {
                            "providers": {
                                beta_provider: dsh_web._managed_catalog_profile(
                                    "beta", models["beta"]
                                ),
                                stale_provider: {"displayName": "Stale"},
                            }
                        },
                    }
                ]
            }
        return {}

    monkeypatch.setattr(dsh_web, "_managed_model_catalog", lambda _request: models)
    monkeypatch.setattr(
        dsh_web,
        "_authorized_model_catalog",
        lambda _request, _user: {"alpha": models["alpha"]},
    )
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})

    asyncio.run(
        dsh_web._sync_managed_model_routes(
            SimpleNamespace(), _user(), _model_context(), target=target
        )
    )

    mutate = next(
        payload for method, payload, _rpc_id in observed if method == "settings.mutate"
    )
    unset_providers = {
        operation["path"][-1]
        for operation in mutate["ops"]
        if operation["op"] == "unset"
    }
    assert unset_providers == {stale_provider}
    assert beta_provider not in unset_providers
    drawing_profile = next(
        operation["value"]
        for operation in mutate["ops"]
        if operation["op"] == "set"
        and operation["path"] == [
            "providers", dsh_web.managed_dsh_provider_name("drawing")
        ]
    )
    assert drawing_profile["imageGeneration"] is True
    assert drawing_profile["apiKeyEnv"] == "WANGLAB_DSH_CATALOG_ONLY"
    assert drawing_profile["models"][0]["id"] == "drawing"
    assert drawing_profile["models"][0]["reasoningEfforts"] is False


def test_shared_catalog_sync_drops_duplicate_generic_model_alias(monkeypatch):
    precise = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
        "provider_family": "deepseek",
        "info": {"meta": {"tags": [{"name": "China"}]}},
    }
    generic = {
        **precise,
        "id": "Deepseek",
        "name": "Deepseek",
        "preset": True,
    }
    models = {model["id"]: model for model in (generic, precise)}
    target = dsh_web.DshProxyTarget(
        base_url="http://dsh-worker-1:8000/agent",
        headers={},
        connection={},
        policy_id="shared-dsh",
        context_id="default",
        direct=False,
    )
    observed = []
    generic_provider = dsh_web.managed_dsh_provider_name("Deepseek")

    async def target_rpc(_target, method, payload, *, rpc_id):
        observed.append((method, payload, rpc_id))
        if method == "settings.describe":
            return {
                "namespaces": [
                    {
                        "ns": "llm-pi-ai",
                        "revision": 1,
                        "value": {
                            "providers": {
                                generic_provider: dsh_web._managed_catalog_profile(
                                    "Deepseek", generic
                                )
                            }
                        },
                    }
                ]
            }
        return {}

    request = _request({
        model_id: {**model, "urlIdx": 1, "info": {**model["info"], "id": model_id}}
        for model_id, model in models.items()
    })
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})

    asyncio.run(
        dsh_web._sync_managed_model_routes(
            request, _user(), _model_context(), target=target
        )
    )

    mutate = next(
        payload for method, payload, _rpc_id in observed if method == "settings.mutate"
    )
    set_providers = {
        operation["path"][-1] for operation in mutate["ops"] if operation["op"] == "set"
    }
    assert set_providers == {dsh_web.managed_dsh_provider_name("Deepseek v4 flash")}
    assert generic_provider not in set_providers
    assert {
        operation["path"][-1]
        for operation in mutate["ops"]
        if operation["op"] == "unset"
    } == {generic_provider}


@pytest.mark.parametrize("shared", [False, True])
def test_catalog_sync_prepares_current_policy_and_signature_off_event_loop(monkeypatch, shared):
    import threading

    owner_thread = threading.get_ident()
    models = {"alpha": {"id": "alpha", "contextWindow": 256_000}}
    stages = []
    calls = []
    real_dumps = json.dumps

    def catalog(*_args):
        assert threading.get_ident() != owner_thread
        stages.append("catalog")
        return models

    def profile(model_id, model):
        assert threading.get_ident() != owner_thread
        stages.append("profile")
        return {"models": [{"id": model_id, "contextWindow": model["contextWindow"]}]}

    def encode(*args, **kwargs):
        assert threading.get_ident() != owner_thread
        stages.append("signature")
        return real_dumps(*args, **kwargs)

    async def target_rpc(_target, method, payload, *, rpc_id):
        calls.append(method)
        if method == "settings.describe":
            return {"namespaces": [{"ns": "llm-pi-ai", "revision": 1, "value": {"providers": {}}}]}
        return {}

    monkeypatch.setattr(dsh_web, "_managed_model_catalog", catalog if shared else lambda *_args: pytest.fail("Nonshared routes require user authorization"))
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", catalog if not shared else lambda *_args: pytest.fail("Shared routes retain every managed model"))
    monkeypatch.setattr(dsh_web, "_managed_catalog_profile", profile)
    monkeypatch.setattr(dsh_web.json, "dumps", encode)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_tasks", {})
    target = dsh_web.DshProxyTarget("http://worker/agent", {}, {}, "shared-dsh" if shared else "user", "default", False)

    async def scenario():
        for _ in range(2):
            await dsh_web._sync_managed_model_routes(SimpleNamespace(), _user(), _model_context(), target=target)
        models["alpha"]["contextWindow"] = 512_000
        await dsh_web._sync_managed_model_routes(SimpleNamespace(), _user(), _model_context(), target=target)

    asyncio.run(scenario())
    assert stages == ["catalog", "profile", "signature"] * 3
    assert calls == ["settings.describe", "settings.mutate"] * 2


def test_shared_catalog_sync_runs_once_for_each_worker(monkeypatch):
    models = {
        "alpha": {"id": "alpha", "name": "Alpha", "api_type": "responses"},
    }
    targets = [
        dsh_web.DshProxyTarget(
            base_url=f"http://dsh-worker-{index}:8000/agent",
            headers={},
            connection={},
            policy_id="shared-dsh",
            context_id="default",
            direct=False,
        )
        for index in (1, 2)
    ]
    calls = {target.base_url: [] for target in targets}

    async def target_rpc(target, method, payload, *, rpc_id):
        calls[target.base_url].append(method)
        if method == "settings.describe":
            return {
                "namespaces": [
                    {
                        "ns": "llm-pi-ai",
                        "revision": 1,
                        "value": {"providers": {}},
                    }
                ]
            }
        return {}

    monkeypatch.setattr(dsh_web, "_managed_model_catalog", lambda _request: models)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})

    async def scenario():
        for target in targets:
            await dsh_web._sync_managed_model_routes(
                SimpleNamespace(), _user(), _model_context(), target=target
            )
            # A stable administrator directory stays hot until explicit model
            # invalidation; opening another conversation must not probe DSH.
            await dsh_web._sync_managed_model_routes(
                SimpleNamespace(), _user(), _model_context(), target=target
            )

    asyncio.run(scenario())

    assert calls == {
        target.base_url: ["settings.describe", "settings.mutate"] for target in targets
    }


@pytest.mark.parametrize("failure", [False, True])
def test_shared_catalog_sync_coalesces_concurrent_startups_and_survives_navigation(monkeypatch, failure):
    models = {"alpha": {"id": "alpha", "name": "Alpha", "api_type": "responses"}}
    monkeypatch.setattr(dsh_web, "_managed_model_catalog", lambda _request: models)
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_tasks", {})
    calls = []

    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        joined = asyncio.Event()
        waiters = []
        shield = asyncio.shield

        def retain_reconciliation(task):
            waiters.append(task)
            if len(waiters) == 5:
                joined.set()
            return shield(task)

        monkeypatch.setattr(dsh_web.asyncio, "shield", retain_reconciliation)

        async def target_rpc(_target, method, payload, *, rpc_id):
            calls.append(method)
            if method == "settings.describe":
                entered.set()
                await release.wait()
                if failure:
                    raise asyncio.TimeoutError("worker settings timeout")
                return {"namespaces": [{"ns": "llm-pi-ai", "revision": 1, "value": {"providers": {}}}]}
            return {}

        monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)

        async def synchronize(context_id):
            target = dsh_web.DshProxyTarget("http://worker/agent", {}, {}, "shared-dsh", context_id, False)
            await dsh_web._sync_managed_model_routes(SimpleNamespace(), _user(), _model_context(), target=target)

        cancelled = asyncio.create_task(synchronize("first"))
        await entered.wait()
        others = [asyncio.create_task(synchronize(str(index))) for index in range(4)]
        # Catalog reads now use worker threads. Wait for the actual shared
        # reconciliation boundary, not one arbitrary event-loop scheduling tick.
        await asyncio.wait_for(joined.wait(), 2)
        assert all(task is waiters[0] for task in waiters)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        release.set()
        outcomes = await asyncio.gather(*others, return_exceptions=True)
        assert all(isinstance(value, asyncio.TimeoutError) for value in outcomes) if failure else outcomes == [None] * 4
        assert calls == (["settings.describe"] if failure else ["settings.describe", "settings.mutate"])
        if failure:
            # A later explicit retry can recover; the failed task is not cached.
            with pytest.raises(asyncio.TimeoutError):
                await synchronize("retry")
            assert calls == ["settings.describe", "settings.describe"]
        else:
            dsh_web.invalidate_managed_model_catalog_cache()
            await synchronize("refresh")
            assert calls == ["settings.describe", "settings.mutate"]
            models["beta"] = {"id": "beta", "name": "Beta", "api_type": "responses"}
            await synchronize("changed")
            assert calls == ["settings.describe", "settings.mutate"] * 2

    asyncio.run(scenario())


def test_shared_catalog_sync_retries_current_native_revision_conflict(monkeypatch):
    monkeypatch.setattr(dsh_web, "_managed_model_catalog", lambda _request: {
        "alpha": {"id": "alpha", "name": "Alpha", "api_type": "responses"},
    })
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_tasks", {})
    revisions = []

    async def target_rpc(_target, method, payload, *, rpc_id):
        if method == "settings.describe":
            return {"namespaces": [{"ns": "llm-pi-ai", "revision": len(revisions) + 1, "value": {"providers": {}}}]}
        revisions.append(payload["expectedRevision"])
        if len(revisions) == 1:
            raise RuntimeError("DSH settings.mutate failed: settings/conflict: changed revision")
        return {}

    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    target = dsh_web.DshProxyTarget("http://worker/agent", {}, {}, "shared-dsh", "default", False)
    asyncio.run(dsh_web._sync_managed_model_routes(SimpleNamespace(), _user(), _model_context(), target=target))
    assert revisions == [1, 2]


def test_selection_persists_only_the_model_route(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    context = _model_context()
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    persisted = {}

    def save(session_id, **values):
        persisted.update(session_id=session_id, **values)
        return object()

    monkeypatch.setattr(dsh_web.Agents, "set_session_model", save)
    remembered = []
    monkeypatch.setattr(
        dsh_web,
        "_remember_reasoning_effort",
        lambda _user, model_id, effort: remembered.append((model_id, effort)),
    )
    response = {
        "type": "server-response",
        "rpcId": "select-1",
        "result": {
            "ok": True,
            "value": {
                "selected": {
                    "provider": "deepseek-official",
                    "model": "deepseek-v4-flash",
                    "reasoningEffort": "adapter-owned-v9",
                }
            },
        },
    }

    body, error = dsh_web._persist_dsh_selection_response(
        json.dumps(response).encode(), request, _user(), context
    )

    assert error is None
    assert persisted == {
        "session_id": "agent-session-a",
        "user_id": "user-a",
        "model_id": "flash-alias",
        "protocol": "openai-responses",
    }
    assert json.loads(body)["result"]["value"]["selected"]["model"] == "flash-alias"
    assert remembered == [("flash-alias", "adapter-owned-v9")]


@pytest.mark.parametrize("resolution,qualities", [("2K", ["1K", "2K"]), ("4K", ["1K", "4K"])])
def test_image_selection_remembers_resolution_but_resets_ratio_on_model_selection(monkeypatch, resolution, qualities):
    model = {"id": "image-alias", "name": "Image", "urlIdx": 1, "api_type": "openai",
             "info": {"meta": {"capabilities": {"is_image_model": True, "image_quality_selection": True, "image_aspect_ratio_selection": True, "image_resolutions": qualities}}}}
    request = _request({model["id"]: model})
    context = _model_context()
    context.session.model_id = model["id"]
    options = {"resolution": resolution, "aspectRatio": "16:9"}
    context.session.context_state["image_options"] = options
    user = _user()
    user.settings = {"wangh": {"image_resolution": resolution}}
    envelope = {"type": "client-request", "rpcId": "image-choice", "method": "session.selectModel",
                "payload": {"sessionId": context.harness_session_id, "provider": "Image",
                            "model": model["id"], "reasoningEffort": "high"}}
    normalized, match = dsh_web._normalize_session_model_selection(envelope, request, user, context)
    assert match[0] == model["id"]
    assert normalized["payload"]["imageGeneration"] == {"resolution": resolution, "aspectRatio": "auto"}
    assert "reasoningEffort" not in normalized["payload"]
    assert dsh_web._session_image_options(_model_context(), model["id"]) == {"resolution": "1K", "aspectRatio": "auto"}
    assert dsh_web._session_image_options(_model_context(), model["id"], user) == {"resolution": resolution, "aspectRatio": "auto"}
    assert dsh_web._session_image_options(context, model["id"], user) == options
    explicit, _ = dsh_web._normalize_session_model_selection(
        {**envelope, "payload": {**envelope["payload"], "imageGeneration": options}}, request, user, context,
    )
    assert explicit["payload"]["imageGeneration"] == options
    saved = []
    remembered = []
    monkeypatch.setattr(dsh_web.Agents, "set_session_model", lambda session_id, **values: saved.append((session_id, values)) or object())
    monkeypatch.setattr(dsh_web, "_remember_reasoning_effort", lambda *_args: pytest.fail("images have no thinking selection"))
    monkeypatch.setattr(dsh_web, "_remember_image_resolution", lambda owner, value: remembered.append((owner.id, value)))
    response = {"type": "server-response", "rpcId": "image-choice", "result": {"ok": True, "value": {
        "selected": {"provider": dsh_web.managed_dsh_provider_name(model["id"]), "model": model["id"]},
    }}}
    body, error = dsh_web._persist_dsh_selection_response(
        json.dumps(response).encode(), request, _user(), context, requested_image_options=options,
    )
    assert error is None
    assert saved[0][0] == context.session.id
    assert saved[0][1]["user_id"] == "user-a"
    assert saved[0][1]["image_options"] == options
    assert json.loads(body)["result"]["value"]["selected"]["imageGeneration"] == options
    assert remembered == [("user-a", resolution)]


def test_reasoning_effort_write_refreshes_the_request_user(monkeypatch):
    user = SimpleNamespace(
        id="user-a",
        settings={"appearance": {"theme": "dark"}},
    )
    stored = SimpleNamespace(
        settings={
            "appearance": {"theme": "dark"},
            "wangh": {"reasoning_efforts": {"managed-gpt": "high"}},
        }
    )
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: user)
    monkeypatch.setattr(
        dsh_web.Users,
        "update_wangh_reasoning_effort_by_id",
        lambda _user_id, _model_id, _effort: stored,
    )

    preferences = dsh_web._remember_reasoning_effort(user, "managed-gpt", "high")

    assert preferences == {"managed-gpt": "high"}
    assert dsh_web._reasoning_effort_preferences(user) == {"managed-gpt": "high"}
    assert user.settings["appearance"] == {"theme": "dark"}


def test_rejected_dsh_selection_is_not_persisted(monkeypatch):
    called = False

    def save(*_args, **_kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(dsh_web.Agents, "set_session_model", save)
    body = {
        "type": "server-response",
        "rpcId": "select-2",
        "result": {
            "ok": False,
            "error": {"code": "model-unavailable", "message": "unsupported effort"},
        },
    }

    returned, error = dsh_web._persist_dsh_selection_response(
        json.dumps(body).encode(), _request({}), _user(), _model_context()
    )

    assert error is None
    assert returned == json.dumps(body).encode()
    assert called is False


@pytest.mark.parametrize("mode", ["minimal", "standard"])
@pytest.mark.parametrize("durable", [False, True])
def test_workspace_replacement_restores_choices_and_keeps_retry_state(monkeypatch, mode, durable):
    context = _model_context()
    context.session.context_state = {"agent_preset": mode, "agent_mode": mode}
    if not durable:
        context.session.id = None
    user = _user()
    values = {
        "permissions": {"currentValue": "read-only"},
        "plan": {"active": False, "pending": mode == "standard"},
        "modelSelection": {"next": {"provider": "managed", "model": "flash-alias", "reasoningEffort": "high"}},
        "enabledTools": {"tools": ["read", "web_search"], "source": "user", "subagentsEnabled": False, "webToolOverrides": {"fetch": False}},
        "enabledSkills": {"skills": [], "source": "user"},
    }
    pending = {"session_id": context.harness_session_id, "values": values}
    draft = {"harness_session_id": context.harness_session_id, "workspace_initialization": pending}
    if durable:
        context.session.context_state["workspace_initialization"] = pending
    monkeypatch.setattr(dsh_web, "_draft_contexts", {} if durable else {(user.id, context.chat_id): draft})

    def update_context(_id, *, state, **_kwargs):
        context.session.context_state = state
        return context.session

    monkeypatch.setattr(dsh_web.Agents, "update_context", update_context)
    normalized = dsh_web._normalize_scoped_rpc_envelope(context, {"method": "session.create", "payload": {}}, user)
    assert normalized["payload"]["permissionPreset"] == "read-only"
    assert normalized["payload"]["agentPreset"] == mode
    assert asyncio.run(dsh_web._new_draft_mode_defaults(None, user, context)) is None
    calls = []
    fail = True

    async def rpc(_target, method, payload, *, rpc_id):
        calls.append((method, payload))
        if method == "tool.select" and fail:
            raise RuntimeError("selection unavailable")
        return {}

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    with pytest.raises(RuntimeError, match="selection unavailable"):
        asyncio.run(dsh_web._restore_workspace_initialization(None, user, context, pending))
    assert dsh_web._workspace_initialization(user, context) == pending
    calls.clear()
    fail = False
    asyncio.run(dsh_web._restore_workspace_initialization(None, user, context, pending))
    assert dsh_web._workspace_initialization(user, context) is None
    assert calls[:3] == [
        ("session.selectModel", {"sessionId": "dsh-a", "provider": "managed", "model": "flash-alias", "reasoningEffort": "high"}),
        ("skill.select", {"sessionId": "dsh-a", "skills": []}),
        ("tool.select", {"sessionId": "dsh-a", "tools": ["read", "web_search"], "subagentsEnabled": False, "webToolOverrides": {"fetch": False}}),
    ]
    assert len(calls) == (4 if mode == "standard" else 3)
    if mode == "standard":
        assert calls[-1][1]["args"]["line"] == "/plan"


@pytest.mark.parametrize("folder_id", [None, "folder-project"])
@pytest.mark.parametrize("mode", ["minimal", "standard"])
@pytest.mark.parametrize("native_created", [False, True])
def test_draft_folder_switch_preserves_native_settings(monkeypatch, _workspace_project, folder_id, mode, native_created):
    import time
    draft_id = "draft-" + "f" * 32
    user = _user()
    prior_project = 42 if folder_id is None else None
    state = {
        "model_id": "flash-alias", "protocol": "responses", "project_id": prior_project,
        "workspace_folder_id": "folder-project" if prior_project else None,
        "workspace_root": dsh_web.conversation_workspace_path(prior_project, user.id, draft_id),
        "harness_session_id": "old-native",
        "agent_mode": mode, "agent_preset": mode,
        "updated_at": time.time(),
    }
    if native_created:
        state["native_harness_session_id"] = "old-native"
    native_root = state["workspace_root"]
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, draft_id): state})
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda *_: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_: None)
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_a, **_k: [])
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_a: False)
    monkeypatch.setattr(dsh_web, "_resolve_target", lambda *_a, **_k: asyncio.sleep(0, result=None))
    calls = []
    values = {"permissions": {"currentValue": "read-only"}, "plan": {"active": mode == "standard", "pending": False},
        "enabledTools": {"tools": ["read"], "subagentsEnabled": False}}

    async def rpc(_target, method, payload, *, rpc_id):
        calls.append(method)
        return {"asOfSeq": 3, "values": values} if method == "session.projections" else {}

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"folderId": folder_id, "projectId": None}))

    async def exercise():
        result = await dsh_web.bind_dsh_chat_workspace(request, draft_id, user)
        await asyncio.gather(*dsh_web._workspace_archive_tasks)
        return result

    result = asyncio.run(exercise())
    assert result["folderId"] == folder_id
    assert result["sessionId"] == "old-native"
    assert result["root"] == native_root
    assert result["chatId"] == draft_id and result["chatPath"] == "/"
    assert state["agent_mode"] == mode
    assert state["model_id"] == "flash-alias"
    assert state["workspace_folder_selected"] is True
    assert state.get("native_harness_session_id") == ("old-native" if native_created else None)
    assert "workspace_initialization" not in state
    assert calls == []
    assert dsh_web._ephemeral_draft_context(user, draft_id, None).session["context_state"]["workspace_folder_selected"] is True


def test_concurrent_draft_folder_selection_reuses_the_committed_binding(monkeypatch, _workspace_project):
    """Repeated selection waits for materialization and keeps the native identity."""
    import time

    draft_id = "draft-" + "b" * 32
    user = _user()
    state = {
        "model_id": "flash-alias", "protocol": "responses", "project_id": None,
        "workspace_folder_id": None,
        "workspace_root": dsh_web.conversation_workspace_path(None, user.id, draft_id),
        "harness_session_id": "old-native", "native_harness_session_id": "old-native",
        "agent_mode": "standard", "agent_preset": "standard", "updated_at": time.time(),
    }
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, draft_id): state})
    monkeypatch.setattr(dsh_web, "_draft_materialization_locks", {})
    monkeypatch.setattr(dsh_web, "_workspace_rebind_locks", {})
    monkeypatch.setattr(dsh_web, "_workspace_archive_tasks", set())
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda *_a: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_a: None)
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_a: False)
    monkeypatch.setattr(dsh_web, "_resolve_target", lambda *_a, **_k: asyncio.sleep(0, result=None))
    request = _surface_request(json=lambda: asyncio.sleep(0, result={"folderId": "folder-project", "projectId": None}))
    values = {
        "permissions": {"currentValue": "read-only"},
        "modelSelection": {"next": {"provider": "managed", "model": "flash-alias", "reasoningEffort": "high"}},
        "enabledTools": {"tools": ["read"], "subagentsEnabled": False},
    }
    pending = {"session_id": "old-native", "values": values}
    state["workspace_initialization"] = pending
    calls = []

    async def exercise():
        async def rpc(_target, method, payload, *, rpc_id):
            pytest.fail("folder filing must not contact native DSH")

        monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
        lock = dsh_web._draft_materialization_locks.setdefault((user.id, draft_id), asyncio.Lock())
        await lock.acquire()
        first = asyncio.create_task(dsh_web.bind_dsh_chat_workspace(request, draft_id, user))
        repeated = asyncio.create_task(dsh_web.bind_dsh_chat_workspace(request, draft_id, user))
        await asyncio.sleep(0)
        assert not first.done() and not repeated.done()
        lock.release()
        results = await asyncio.gather(first, repeated)
        await asyncio.gather(*dsh_web._workspace_archive_tasks)
        return results

    first, repeated = asyncio.run(exercise())
    assert first == repeated
    assert first["modelDirectoryCacheKey"] == "existing-owner-key"
    assert first["modelDirectoryRevision"] == "existing-authorized-revision"
    assert first["reload"] is False
    assert first["chatId"] == draft_id and first["chatPath"] == "/"
    assert first["sessionId"] == "old-native"
    assert state["workspace_initialization"] == pending
    assert calls == []


@pytest.mark.parametrize("winner", ["prompt", "binding"])
@pytest.mark.parametrize("folder_id", ["folder-project", "folder-owned"])
def test_first_prompt_and_folder_binding_cannot_replace_an_admitted_root(monkeypatch, _workspace_project, winner, folder_id):
    import time

    draft_id = "draft-" + "c" * 32
    user = _user()
    state = {
        "model_id": "flash-alias", "protocol": "responses", "project_id": None,
        "workspace_folder_id": None,
        "workspace_root": dsh_web.conversation_workspace_path(None, user.id, draft_id),
        "harness_session_id": "old-native", "native_harness_session_id": "old-native",
        "agent_mode": "minimal", "agent_preset": "minimal", "updated_at": time.time(),
    }
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, draft_id): state})
    monkeypatch.setattr(dsh_web, "_draft_materialization_locks", {})
    monkeypatch.setattr(dsh_web, "_workspace_archive_tasks", set())
    monkeypatch.setattr(dsh_web.Chats, "get_chat_by_id", lambda *_: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_: None)
    monkeypatch.setattr(dsh_web.Agents, "list_runs", lambda *_a, **_k: [])
    admitted = []
    monkeypatch.setattr(dsh_web.Agents, "has_run_for_chat", lambda *_a: bool(admitted))
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "ensure_sufficient_credit", lambda *_a, **_k: None)
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_a: None)
    monkeypatch.setattr(dsh_web, "_model_for_chat", lambda *_a: ("flash-alias", {}))
    monkeypatch.setattr(dsh_web, "_resolve_target", lambda *_a, **_k: asyncio.sleep(0, result=None))
    old_context = dsh_web._ephemeral_draft_context(user, draft_id, None)
    folders = dsh_web.Folders.get_folders_by_user_id(user.id)
    folders.append(SimpleNamespace(id="folder-owned", name="Owned", parent_id=None, meta={}))
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_a: folders)
    binding_request = _surface_request(json=lambda: asyncio.sleep(0, result={"folderId": folder_id, "projectId": None}))

    async def exercise():
        files_entered = asyncio.Event()
        release_files = asyncio.Event()
        materializing = asyncio.Event()
        release_materialization = asyncio.Event()

        async def commit(_request, _user, _context, _session_id, content, *, request_id=None):
            files_entered.set()
            if winner == "binding":
                await release_files.wait()
            return content

        def prepare(**kwargs):
            admitted.append(kwargs["metadata"]["harness_session_id"])
            return SimpleNamespace(id="admitted-run"), False

        async def materialize(context, _user, _model_id):
            async with dsh_web._draft_materialization_locks.setdefault((user.id, draft_id), asyncio.Lock()):
                materializing.set()
                await release_materialization.wait()
                return context

        async def accepted(*_args):
            return dsh_web._rpc_ok("prompt", {"accepted": True})

        async def prepare_workspace(_request, _user, context):
            # Successful file preparation can refresh a retained receipt
            # context. It must not erase the prompt's original folder snapshot.
            latest = dsh_web._ephemeral_draft_context(user, draft_id, None)
            context.session["context_state"] = dict(latest.session["context_state"])
            return latest.workspace_root

        monkeypatch.setattr(dsh_web, "_commit_native_prompt_files", commit)
        monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", prepare_workspace)
        monkeypatch.setattr(dsh_web, "prepare_agent_run", prepare)
        monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", materialize)
        monkeypatch.setattr(dsh_web, "_wait_for_prompt_admission", accepted)
        envelope = {"type": "client-request", "rpcId": "prompt", "method": "session.prompt", "payload": {
            "sessionId": "old-native", "requestId": "prompt", "mode": "queue", "content": [{"type": "text", "text": "hello"}],
        }}
        prompt = asyncio.create_task(dsh_web._handoff_scoped_prompt(SimpleNamespace(), user, old_context, envelope))
        if winner == "prompt":
            await asyncio.wait_for(materializing.wait(), 1)
            assert admitted == ["old-native"]
            binding = asyncio.create_task(dsh_web.bind_dsh_chat_workspace(binding_request, draft_id, user))
            await asyncio.sleep(0)
            release_materialization.set()
            with pytest.raises(HTTPException) as refused:
                await binding
            assert refused.value.status_code == 409
            assert state["harness_session_id"] == "old-native"
            assert state["workspace_folder_id"] is None
            assert json.loads((await prompt).body)["result"]["ok"] is True
        else:
            await asyncio.wait_for(files_entered.wait(), 1)
            result = await dsh_web.bind_dsh_chat_workspace(binding_request, draft_id, user)
            assert result["sessionId"] == "old-native"
            assert result["folderId"] == folder_id
            release_files.set()
            assert json.loads((await prompt).body)["result"]["ok"] is False
            assert admitted == []
            await asyncio.gather(*dsh_web._workspace_archive_tasks)

    asyncio.run(exercise())


@pytest.mark.parametrize("raw,expected", [
    ('{"value":{"type":"event","event":{"type":"assistant/delta"}}}', False),
    ('{"value":{"type":"projection","key":"modelSelection"}}', True),
    (b'{"type":"model/selection"}', True),
    (b'{"type":"text"}', False),
])
def test_wire_projection_runs_only_for_frames_with_model_selection(raw, expected):
    assert dsh_web._may_carry_model_selection(raw) is expected


def test_authorized_catalog_is_reused_across_requests_until_access_changes(monkeypatch):
    models = {"visible": {"id": "visible", "urlIdx": 0, "api_type": "chat_completions"}}
    calls = []

    def filter_models(candidates, user):
        calls.append(user.id)
        return list(candidates)

    monkeypatch.setattr(dsh_web, "get_filtered_models", filter_models)
    app = _request(models).app

    def request():
        return SimpleNamespace(state=SimpleNamespace(), app=app)

    dsh_web.invalidate_managed_model_catalog_cache()
    first = dsh_web._authorized_model_catalog(request(), _user())
    # A later request (opening a chat issues several) reuses the filtered view.
    second = dsh_web._authorized_model_catalog(request(), _user())
    assert second is first and calls == ["user-a"]
    # A model, grant or group change re-filters for every user.
    dsh_web.invalidate_managed_model_catalog_cache()
    dsh_web._authorized_model_catalog(request(), _user())
    assert calls == ["user-a", "user-a"]
