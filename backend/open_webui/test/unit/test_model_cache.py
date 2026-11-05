import asyncio
from types import SimpleNamespace

from open_webui.routers import dsh_web
from open_webui.utils.model_cache import invalidate_model_directory


def test_model_directory_invalidation_reloads_policy_and_retains_route_signature(monkeypatch):
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(MODELS={"model-a": {"id": "model-a"}})
        )
    )
    sync_key = (1, "shared", "default", "http://worker/agent")
    sync_completed = {sync_key: ("sig", 1.0)}
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", sync_completed)
    monkeypatch.setattr(dsh_web, "_managed_model_catalog_cache", (object(), "connections", 1.0, {}))
    sync_locks = {sync_key: object()}
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", sync_locks)

    asyncio.run(invalidate_model_directory(request))

    assert request.app.state.MODELS == {}
    assert dsh_web._managed_model_catalog_cache is None
    assert dsh_web._catalog_sync_completed is sync_completed
    assert sync_completed == {sync_key: ("sig", 1.0)}
    assert dsh_web._catalog_sync_locks == sync_locks


class _GenerationRedis:
    def __init__(self):
        self.value = None

    def get(self, key):
        assert key == dsh_web._MANAGED_MODEL_CATALOG_GENERATION_KEY
        return self.value

    def incr(self, key):
        assert key == dsh_web._MANAGED_MODEL_CATALOG_GENERATION_KEY
        self.value = str(int(self.value or 0) + 1)
        return int(self.value)


def _catalog_fixture(monkeypatch, redis, clock):
    from unittest.mock import Mock

    from open_webui.utils import model_cache

    rows = {"name": "Model A"}
    reads = Mock(side_effect=lambda *_a: [("model-a", {
        "id": "model-a", "name": rows["name"], "info": {"id": "model-a"}})])
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()), state=None)
    monkeypatch.setattr(dsh_web, "_managed_model_catalog_cache", None)
    monkeypatch.setattr(dsh_web, "_managed_model_catalog_generation", None)
    monkeypatch.setattr(dsh_web, "_model_catalog_redis", lambda: redis)
    monkeypatch.setattr(dsh_web, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(dsh_web, "_model_connection_directory", lambda request: None)
    monkeypatch.setattr(dsh_web, "_managed_model_state_candidates", reads)
    monkeypatch.setattr(dsh_web, "_enabled_model_connection", lambda *_a, **_kw: {"urlIdx": 0, "api_type": "responses"})
    monkeypatch.setattr(dsh_web, "protocol_for_model", lambda model: "responses")
    monkeypatch.setattr(model_cache, "model_connection_cache_key", lambda request: "connection")
    return request, rows, reads


def test_shared_generation_extends_catalog_cache_until_another_worker_invalidates(monkeypatch):
    redis = _GenerationRedis()
    clock = [0.0]
    request, rows, reads = _catalog_fixture(monkeypatch, redis, clock)

    assert dsh_web._managed_model_catalog(request)["model-a"]["name"] == "Model A"
    rows["name"] = "Model B"
    clock[0] = dsh_web._MANAGED_MODEL_CATALOG_CACHE_SECONDS + 1
    assert dsh_web._managed_model_catalog(request)["model-a"]["name"] == "Model A"
    assert reads.call_count == 1

    # Another worker commits a model or access-grant change and publishes it.
    redis.incr(dsh_web._MANAGED_MODEL_CATALOG_GENERATION_KEY)
    assert dsh_web._managed_model_catalog(request)["model-a"]["name"] == "Model B"
    assert reads.call_count == 2

    rows["name"] = "Model C"
    clock[0] += dsh_web._MANAGED_MODEL_CATALOG_SHARED_CACHE_SECONDS
    assert dsh_web._managed_model_catalog(request)["model-a"]["name"] == "Model C"


def test_catalog_keeps_one_second_bound_without_shared_generation(monkeypatch):
    clock = [0.0]
    request, rows, reads = _catalog_fixture(monkeypatch, None, clock)

    dsh_web._managed_model_catalog(request)
    rows["name"] = "Model B"
    clock[0] = dsh_web._MANAGED_MODEL_CATALOG_CACHE_SECONDS + 0.01
    assert dsh_web._managed_model_catalog(request)["model-a"]["name"] == "Model B"
    assert reads.call_count == 2


def test_catalog_falls_back_to_short_bound_when_generation_read_fails(monkeypatch):
    class BrokenRedis(_GenerationRedis):
        def get(self, key):
            raise ConnectionError("redis down")

    clock = [0.0]
    redis = _GenerationRedis()
    request, rows, reads = _catalog_fixture(monkeypatch, redis, clock)
    dsh_web._managed_model_catalog(request)
    monkeypatch.setattr(dsh_web, "_model_catalog_redis", lambda: BrokenRedis())
    rows["name"] = "Model B"
    clock[0] = dsh_web._MANAGED_MODEL_CATALOG_CACHE_SECONDS + 0.01
    assert dsh_web._managed_model_catalog(request)["model-a"]["name"] == "Model B"


def test_invalidation_publishes_shared_generation(monkeypatch):
    redis = _GenerationRedis()
    monkeypatch.setattr(dsh_web, "_model_catalog_redis", lambda: redis)
    monkeypatch.setattr(dsh_web, "_managed_model_catalog_cache", (object(), "connections", 1.0, {}))

    dsh_web.invalidate_managed_model_catalog_cache()

    assert dsh_web._managed_model_catalog_cache is None
    assert redis.value == "1"
