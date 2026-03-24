import logging

from fastapi import Request

from open_webui.socket.utils import RedisDict

log = logging.getLogger(__name__)


async def invalidate_model_caches(request: Request):
    from open_webui.routers import ollama, openai

    for label, loader in (
        ("openai", openai.get_all_models),
        ("ollama", ollama.get_all_models),
    ):
        cache = getattr(loader, "cache", None)
        if cache is None:
            continue

        try:
            await cache.clear()
        except Exception as e:
            log.warning(f"Failed to clear {label} model cache: {e}")

    request.app.state.OPENAI_MODELS = {}
    request.app.state.OLLAMA_MODELS = {}
    request.app.state.BASE_MODELS = []

    models_state = getattr(request.app.state, "MODELS", {})
    if isinstance(models_state, RedisDict):
        models_state.set({})
    else:
        request.app.state.MODELS = {}
