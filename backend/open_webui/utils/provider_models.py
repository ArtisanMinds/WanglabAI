from __future__ import annotations

from typing import Any, Optional

THINKING_MODE_ORDER = {
    "flash": 0,
    "chat": 1,
    "instant": 2,
    "think": 3,
    "low": 4,
    "medium": 5,
    "high": 6,
    "xhigh": 7,
    "max": 7,
}

ALLOWED_PROVIDER_MODES = {
    "gemini": {"flash", "chat", "low", "medium", "high"},
    "anthropic": {"chat", "low", "medium", "high", "max"},
    "responses": {"instant", "low", "medium", "high", "max"},
    "mix_think": {"instant", "think"},
}


def _clean_part(value: Any) -> str:
    return str(value or "").strip()


def _split_mapping_entry(raw: Any) -> list[str]:
    text = _clean_part(raw)
    if not text:
        return []
    return [_clean_part(part) for part in text.split(";")]


def _split_model_and_modes(text: str) -> tuple[str, list[str]]:
    parts = [_clean_part(part) for part in text.split(",")]
    if not parts:
        return "", []
    return parts[0], [part.lower() for part in parts[1:] if part]


DEFAULT_PROVIDER_MODES = {
    "gemini": ["flash", "chat", "low", "medium", "high"],
    "anthropic": ["chat", "low", "medium", "high", "max"],
    "responses": ["instant", "low", "medium", "high", "max"],
    "mix_think": ["instant", "think"],
}


_MODE_ALIASES: dict[str, str] = {
    "none": "instant",
    "xhigh": "max",
}


def _normalize_modes(provider: str, modes: list[str]) -> list[str]:
    allowed = ALLOWED_PROVIDER_MODES.get(provider, set())
    ordered_modes: list[str] = []
    seen: set[str] = set()

    for raw_mode in modes:
        mode = _clean_part(raw_mode).lower()
        mode = _MODE_ALIASES.get(mode, mode)
        if mode not in allowed or mode in seen:
            continue
        seen.add(mode)
        ordered_modes.append(mode)

    if not ordered_modes:
        return list(DEFAULT_PROVIDER_MODES.get(provider, []))

    return sorted(ordered_modes, key=lambda mode: THINKING_MODE_ORDER.get(mode, 999))


def _build_response_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 2:
        return None

    display_name = _clean_part(parts[0])
    model_name, thinking_modes = _split_model_and_modes(parts[1])
    thinking_modes = _normalize_modes("responses", thinking_modes)

    if not display_name or not model_name or not thinking_modes:
        return None

    return {
        "provider": "responses",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "model": model_name,
        "thinking_modes": thinking_modes,
        "thinking_default": thinking_modes[0],
    }


def _build_anthropic_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 3:
        return None

    display_name = _clean_part(parts[0])
    chat_model = _clean_part(parts[1])
    messages_model, thinking_modes = _split_model_and_modes(parts[2])
    thinking_modes = _normalize_modes("anthropic", thinking_modes)

    if not display_name or not chat_model or not messages_model or not thinking_modes:
        return None

    full_modes: list[str] = []
    if "chat" not in thinking_modes:
        full_modes.append("chat")
    full_modes.extend(thinking_modes)

    return {
        "provider": "anthropic",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "chat_model": chat_model,
        "messages_model": messages_model,
        "thinking_modes": full_modes,
        "thinking_default": "chat",
    }


def _build_gemini_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 4:
        return None

    display_name = _clean_part(parts[0])
    flash_model = _clean_part(parts[1])
    chat_model = _clean_part(parts[2])
    think_model, thinking_modes = _split_model_and_modes(parts[3])
    thinking_modes = _normalize_modes("gemini", thinking_modes)

    if (
        not display_name
        or not flash_model
        or not chat_model
        or not think_model
        or not thinking_modes
    ):
        return None

    full_modes: list[str] = []
    for mode in ("flash", "chat"):
        if mode not in thinking_modes:
            full_modes.append(mode)
    full_modes.extend(thinking_modes)

    return {
        "provider": "gemini",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "flash_model": flash_model,
        "chat_model": chat_model,
        "think_model": think_model,
        "thinking_modes": full_modes,
        "thinking_default": "chat",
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
        "instant_model": instant_model,
        "think_model": think_model,
        "thinking_modes": ["instant", "think"],
        "thinking_default": "instant",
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

    if len(parts) != 1:
        return None

    model_name = parts[0]
    if not model_name:
        return None

    return {
        "provider": provider,
        "display_name": model_name,
        "id": model_name,
        "name": model_name,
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
            _clean_part(entry.get("flash_model")),
            _clean_part(entry.get("chat_model")),
            _clean_part(entry.get("think_model")),
            _clean_part(entry.get("instant_model")),
            _clean_part(entry.get("messages_model")),
        }
        if target in candidates:
            return entry

    return None
