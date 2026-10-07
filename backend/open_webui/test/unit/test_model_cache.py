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
