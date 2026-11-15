"""Chat-model visibility and shared session web-tool defaults."""

WEB_TOOL_MODEL_IDS = frozenset({'deepseek-search', 'deepseek-fetch', 'web_search', 'web_fetch', 'web_research'})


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


def session_web_tool_defaults() -> dict[str, bool]:
    """Default new Chat sessions to web access, ignoring legacy model flags.

    The native session's saved web-tool selection takes precedence over this
    fallback. Work requires both tools independently of this default.
    """
    return {'fetch': True}
