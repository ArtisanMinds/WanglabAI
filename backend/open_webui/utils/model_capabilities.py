"""Chat-model visibility and per-model web-tool defaults, independent of service availability."""

WEB_TOOL_MODEL_IDS = frozenset({'deepseek-search', 'deepseek-fetch'})


def is_web_tool_model(model: dict) -> bool:
    """Recognize request-only services, including configured display aliases."""
    info = model.get('info') if isinstance(model.get('info'), dict) else {}
    sources = [model, info]
    for source in (model, info):
        for key in ('meta', 'openai'):
            if isinstance(source.get(key), dict):
                sources.append(source[key])
    return any(
        str(source.get(key) or '').strip() in WEB_TOOL_MODEL_IDS
        for source in sources
        for key in ('id', 'catalogModelId', 'base_model_id')
    )


def with_default_web_fetch(meta: dict | None, *, enabled: bool = True) -> dict:
    """Default missing Fetch metadata to enabled while preserving explicit choices."""
    result = dict(meta) if isinstance(meta, dict) else {}
    capabilities = result.get('capabilities')
    capabilities = dict(capabilities) if isinstance(capabilities, dict) else {}
    capabilities.setdefault('web_fetch', enabled)
    result['capabilities'] = capabilities
    return result


def model_web_tool_defaults(model: dict) -> dict[str, bool]:
    """Project model defaults for a session; these booleans do not grant a service connection."""
    info = model.get('info') if isinstance(model.get('info'), dict) else {}
    capabilities = {}
    for source in (model, model.get('meta'), info.get('meta')):
        if isinstance(source, dict) and isinstance(source.get('capabilities'), dict):
            capabilities.update(source['capabilities'])
    defaults = {'fetch': capabilities.get('web_fetch') is not False}
    if isinstance(capabilities.get('web_search'), bool):
        defaults['search'] = capabilities['web_search']
    return defaults
