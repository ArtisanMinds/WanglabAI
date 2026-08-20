from __future__ import annotations

from typing import Any, Optional

def _clean_part(value: Any) -> str:
    return str(value or "").strip()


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


def _provider_family(display_name: str) -> str:
    text = _clean_part(display_name)
    return text.split()[0].lower() if text else ""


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
        "provider_family": _provider_family(display_name),
        "model": model_name,
    }


def _build_anthropic_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 2:
        return None

    display_name = _clean_part(parts[0])
    model_name = _split_model_name(parts[1])
    family = _provider_family(display_name)

    if not display_name or not model_name:
        return None

    return {
        "provider": "anthropic",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": family,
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
        "provider_family": _provider_family(display_name),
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
        "provider_family": _provider_family(display_name),
        "instant_model": instant_model,
        "think_model": think_model,
    }


def parse_connection_model_entry(api_type: Optional[str], raw: Any) -> Optional[dict[str, Any]]:
    provider = _clean_part(api_type).lower()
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
        "provider_family": _provider_family(display_name),
        "model": model_name,
    }


def build_configured_model_entries(
    api_type: Optional[str], model_ids: list[Any]
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for raw in model_ids or []:
        parsed = parse_connection_model_entry(api_type, raw)
        if parsed:
            entries.append(parsed)
    return entries


def resolve_connection_model(
    api_type: Optional[str], model_ids: list[Any], requested_model: str
) -> Optional[dict[str, Any]]:
    target = _clean_part(requested_model)
    if not target:
        return None

    for entry in build_configured_model_entries(api_type, model_ids):
        candidates = {
            _clean_part(entry.get("id")),
            _clean_part(entry.get("display_name")),
            _clean_part(entry.get("model")),
            _clean_part(entry.get("instant_model")),
            _clean_part(entry.get("think_model")),
        }
        if target in candidates:
            return entry

    return None
