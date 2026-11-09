import logging
import hashlib
import json

from fastapi import Request

from open_webui.socket.utils import RedisDict

log = logging.getLogger(__name__)


def model_connection_cache_key(request: Request) -> str:
    config = getattr(request.app.state, "config", None)
    values = [
        getattr(config, "ENABLE_OPENAI_API", True),
        getattr(config, "OPENAI_API_BASE_URLS", []),
        getattr(config, "OPENAI_API_CONFIGS", {}),
    ]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


async def invalidate_model_directory(request: Request):
    """Invalidate composed model visibility without rediscovering providers."""

    from open_webui.utils.billing_policy import invalidate_billing_model_catalog

    invalidate_billing_model_catalog()
    models_state = getattr(request.app.state, "MODELS", {})
    if isinstance(models_state, RedisDict):
        models_state.set({})
    else:
        request.app.state.MODELS = {}

    # Import lazily because the DSH router already consumes the model utility.
    from open_webui.routers import dsh_web

    dsh_web.invalidate_managed_model_catalog_cache()


async def invalidate_model_caches(request: Request):
    from open_webui.routers import openai

    for label, loader in (("openai", openai.get_all_models),):
        cache = getattr(loader, "cache", None)
        if cache is None:
            continue

        try:
            await cache.clear()
        except Exception as e:
            log.warning(f"Failed to clear {label} model cache: {e}")

    request.app.state.OPENAI_MODELS = {}
    request.app.state.BASE_MODELS = []
    await invalidate_model_directory(request)
