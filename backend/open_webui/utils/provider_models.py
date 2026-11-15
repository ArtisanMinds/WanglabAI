from __future__ import annotations

from typing import Any, Optional


def _clean_part(value: Any) -> str:
    return str(value or "").strip()


def connection_api_type(value: Any) -> str:
    """Resolve protocol aliases to the provider router's connection identifier."""
    api = _clean_part(value).lower().replace("_", "-")
    return {
        "chat": "openai",
        "chat-completions": "openai",
        "openai-completions": "openai",
        "response": "responses",
        "openai-response": "responses",
        "openai-responses": "responses",
        "messages": "anthropic",
        "anthropic-message": "anthropic",
        "anthropic-messages": "anthropic",
        "google": "gemini",
        "gemini-content": "gemini",
        "google-generative-ai": "gemini",
        "mix-think": "mix_think",
    }.get(api, api)


def _split_mapping_entry(raw: Any) -> list[str]:
    text = _clean_part(raw)
    if not text:
        return []
    return [_clean_part(part) for part in text.split(";")]


def _split_model_name(text: str) -> str:
    """Read the provider model id and ignore legacy local thinking suffixes.

    Older OpenWebUI connection rows used ``model,low,high`` to manufacture a
    WangH-owned thinking vocabulary.  DSH now owns that vocabulary entirely,
    so the suffix is deliberately discarded at this boundary.  Keeping this
    parser tolerant lets existing connection rows continue to identify the
    upstream model without reviving their obsolete settings.
    """

    return _clean_part(text.split(",", 1)[0])


_CATALOG_PROVIDER_ALIASES = {
    "anthropic": "anthropic",
    "claude": "anthropic",
    "deepseek": "deepseek",
    "deepseek-ai": "deepseek",
    "deepseek-official": "deepseek",
    "doubao": "doubao",
    "volcengine": "doubao",
    "bytedance": "doubao",
    "gemini": "google",
    "google": "google",
    "gpt": "openai",
    "chatgpt": "openai",
    "openai": "openai",
    "grok": "xai",
    "xai": "xai",
    "kimi": "moonshotai",
    "moonshot": "moonshotai",
    "moonshotai": "moonshotai",
    "glm": "zai",
    "z-ai": "zai",
    "zai": "zai",
    "zhipu": "zai",
    "zhipu-ai": "zai",
}

_KNOWN_PROVIDER_FAMILIES = frozenset(_CATALOG_PROVIDER_ALIASES.values()) | {
    "mistral",
    "qwen-token-plan",
    "qwen-token-plan-cn",
    "moonshotai",
    "minimax",
    "zai",
}


def _catalog_provider(value: Any) -> str:
    text = _clean_part(value).lower().replace("_", "-")
    return _CATALOG_PROVIDER_ALIASES.get(text, text)


def infer_catalog_provider(model_id: Any) -> str:
    """Infer only provider families with unambiguous model-id namespaces."""
    name = _clean_part(model_id).lower().replace("_", "-")
    name = "-".join(name.split()).rsplit("/", 1)[-1]
    if name.startswith(("doubao-", "seedream-")):
        return "doubao"
    return ""


def _positive_int(*values: Any) -> Optional[int]:
    for value in values:
        if isinstance(value, bool):
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and str(value).strip() in {str(number), f"{number}.0"}:
            return number
    return None


def _legacy_provider_family(provider: str) -> str:
    """Return only the family proven by a legacy connection protocol."""

    return {
        "anthropic": "anthropic",
        "anthropic-messages": "anthropic",
        "gemini": "google",
        "google-generative-ai": "google",
    }.get(provider, "")


def _build_structured_entry(
    provider: str, raw: dict[str, Any]
) -> Optional[dict[str, Any]]:
    """Normalize one OpenCode-style model entry.

    A connection owns the provider and wire API. The ``models`` record key is
    the exact upstream model id and ``name`` is its optional presentation
    label. DSH owns reasoning variants, so this configuration never maps an
    effort to another model id.
    """

    model_name = _split_model_name(_clean_part(raw.get("id") or raw.get("model")))
    display_name = _clean_part(raw.get("name") or raw.get("display_name") or model_name)
    namespace_provider = infer_catalog_provider(model_name)
    catalog_provider = namespace_provider or _catalog_provider(
        raw.get("catalogProvider") or raw.get("catalog_provider")
    )
    family = _clean_part(raw.get("family") or raw.get("provider_family"))
    family = _catalog_provider(family) if family else ""
    if family not in _KNOWN_PROVIDER_FAMILIES:
        family = ""
    if namespace_provider:
        family = namespace_provider
    elif not family:
        family = catalog_provider
    if not model_name or not display_name:
        return None
    context_window = _positive_int(
        raw.get("contextWindow"),
        raw.get("context_window"),
        raw.get("context_length"),
    )
    max_tokens = _positive_int(
        raw.get("maxTokens"),
        raw.get("max_tokens"),
        raw.get("max_output_tokens"),
    )
    return {
        "provider": provider,
        "display_name": display_name,
        "id": model_name,
        "name": display_name,
        "provider_family": family,
        "model": model_name,
        **({"catalogProvider": catalog_provider} if catalog_provider else {}),
        **({"contextWindow": context_window} if context_window else {}),
        **({"maxTokens": max_tokens} if max_tokens else {}),
    }


def _build_response_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 2:
        return None

    display_name = _clean_part(parts[0])
    model_name = _split_model_name(parts[1])

    if not display_name or not model_name:
        return None

    return {
        "provider": "responses",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": "",
        "model": model_name,
    }


def _build_anthropic_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 2:
        return None

    display_name = _clean_part(parts[0])
    model_name = _split_model_name(parts[1])
    if not display_name or not model_name:
        return None

    return {
        "provider": "anthropic",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": "anthropic",
        "model": model_name,
    }


def _build_gemini_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 2:
        return None

    display_name = _clean_part(parts[0])
    model_name = _split_model_name(parts[1])

    if not display_name or not model_name:
        return None

    return {
        "provider": "gemini",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": "google",
        "model": model_name,
    }


def _build_mix_think_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    """Mix Think format: DisplayName;instant_model;think_model"""
    if len(parts) != 3:
        return None

    display_name = _clean_part(parts[0])
    instant_model = _clean_part(parts[1])
    think_model = _clean_part(parts[2])

    if not display_name or not instant_model or not think_model:
        return None

    return {
        "provider": "mix_think",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": "",
        "instant_model": instant_model,
        "think_model": think_model,
    }


def parse_connection_model_entry(
    api_type: Optional[str], raw: Any
) -> Optional[dict[str, Any]]:
    provider = connection_api_type(api_type)
    if isinstance(raw, dict):
        return _build_structured_entry(provider, raw)

    parts = [part for part in _split_mapping_entry(raw) if part]
    if not parts:
        return None

    if provider == "gemini":
        return _build_gemini_entry(parts)

    if provider == "anthropic":
        return _build_anthropic_entry(parts)

    if provider == "responses":
        return _build_response_entry(parts)

    if provider == "mix_think":
        return _build_mix_think_entry(parts)

    if len(parts) > 2:
        return None

    display_name = parts[0]
    model_name = _split_model_name(parts[-1])
    if not display_name or not model_name:
        return None

    return {
        "provider": provider,
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": _legacy_provider_family(provider) or infer_catalog_provider(model_name),
        "model": model_name,
    }


def build_configured_model_entries(
    api_type: Optional[str], models: Any
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if isinstance(models, dict):
        raw_entries = []
        for model_id, config in models.items():
            if not isinstance(config, dict):
                continue
            # The mapping key is the stable model identity. Do not let a
            # duplicated nested id make routing depend on insertion details.
            raw_entries.append({**config, "id": model_id})
    elif isinstance(models, (list, tuple)):
        raw_entries = models
    else:
        raw_entries = []

    for raw in raw_entries:
        parsed = parse_connection_model_entry(api_type, raw)
        if parsed:
            entries.append(parsed)
    return entries


def connection_model_source(config: Any) -> Any:
    """Return structured models, falling back to the legacy list when absent."""

    if not isinstance(config, dict):
        return []
    if "models" in config:
        return config.get("models")
    return config.get("model_ids", [])


def build_connection_model_entries(config: Any) -> list[dict[str, Any]]:
    """Normalize the configured models for one provider connection."""

    if not isinstance(config, dict):
        return []
    return build_configured_model_entries(
        config.get("api_type"), connection_model_source(config)
    )


def has_configured_connection_models(config: Any) -> bool:
    """Return whether a connection explicitly limits its model directory."""

    source = connection_model_source(config)
    return isinstance(source, (dict, list, tuple)) and bool(source)


def resolve_connection_model(
    api_type: Optional[str], models: Any, requested_model: str
) -> Optional[dict[str, Any]]:
    target = _clean_part(requested_model)
    if not target:
        return None

    entries = build_configured_model_entries(api_type, models)
    # Exact route identities win over display aliases, irrespective of order.
    for field in ("id", "model", "instant_model", "think_model"):
        for entry in entries:
            if target == entry.get(field):
                return entry
    folded_target = target.casefold()
    for entry in entries:
        candidates = {
            _clean_part(entry.get("id")),
            _clean_part(entry.get("display_name")),
            _clean_part(entry.get("model")),
            _clean_part(entry.get("instant_model")),
            _clean_part(entry.get("think_model")),
        }
        if target in candidates or folded_target in {
            candidate.casefold() for candidate in candidates
        }:
            return entry

    return None
