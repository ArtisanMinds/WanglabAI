import asyncio
from types import SimpleNamespace

from open_webui.routers import dsh_web
from open_webui.utils.model_cache import invalidate_model_directory


def test_model_directory_invalidation_clears_composed_and_dsh_caches(monkeypatch):
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(MODELS={"model-a": {"id": "model-a"}})
        )
    )
    sync_key = (1, "shared", "default", "http://worker/agent")
    ensure_key = (1, "shared", "default", "http://worker/agent")
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {sync_key: ("sig", 1.0)})
    monkeypatch.setattr(dsh_web, "_catalog_ensure_completed", {ensure_key: 1.0})
    sync_locks = {sync_key: object()}
    ensure_locks = {ensure_key: object()}
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", sync_locks)
    monkeypatch.setattr(dsh_web, "_catalog_ensure_locks", ensure_locks)

    asyncio.run(invalidate_model_directory(request))

    assert request.app.state.MODELS == {}
    assert dsh_web._catalog_sync_completed == {}
    assert dsh_web._catalog_ensure_completed == {}
    assert dsh_web._catalog_sync_locks == sync_locks
    assert dsh_web._catalog_ensure_locks == ensure_locks
