from __future__ import annotations

from typing import Any, Optional

THINKING_MODE_ORDER = {
    "instant": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
    "xhigh": 4,
    "max": 4,
}

ALLOWED_PROVIDER_MODES = {
    "gemini": {"instant", "low", "medium", "high"},
    "anthropic": {"instant", "low", "medium", "high", "max"},
    "deepseek": {"instant", "low", "medium", "high", "max"},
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


def _provider_family(display_name: str) -> str:
    text = _clean_part(display_name)
    return text.split()[0].lower() if text else ""


DEFAULT_PROVIDER_MODES = {
    "gemini": ["instant", "low", "medium", "high"],
    "anthropic": ["instant", "low", "medium", "high", "max"],
    "deepseek": ["instant", "low", "medium", "high", "max"],
    "responses": ["instant", "low", "medium", "high", "max"],
    "mix_think": ["instant", "think"],
}


_MODE_ALIASES: dict[str, str] = {
    "none": "instant",
    "xhigh": "max",
}


_GPT_5_6_MODES = ["low", "medium", "high", "max"]
_GPT_5_6_MODE_ALIASES: dict[str, str] = {"xhigh": "high"}
_GROK_4_5_MODES = ["low", "medium", "high"]
_GROK_4_6_MODES = ["low", "medium", "high", "max"]
_GEMINI_3_7_FLASH_MODES = ["low", "medium", "high"]


def _is_gpt_5_6(model: str) -> bool:
    normalized = _clean_part(model).lower().replace("_", "-").replace(".", "-")
    return "gpt-5-6" in normalized or "gpt56" in normalized.replace("-", "")


def _is_grok_4_5(model: str) -> bool:
    normalized = _clean_part(model).lower().replace("_", "-").replace(".", "-")
    return "grok-4-5" in normalized or "grok45" in normalized.replace("-", "")


def _is_grok_4_6(model: str) -> bool:
    normalized = _clean_part(model).lower().replace("_", "-").replace(".", "-")
    return "grok-4-6" in normalized or "grok46" in normalized.replace("-", "")


def _is_gemini_3_7_flash(model: str) -> bool:
    normalized = _clean_part(model).lower().replace("_", "-").replace(".", "-")
    return "gemini-3-7-flash" in normalized or "gemini37flash" in normalized.replace(
        "-", ""
    )


def _normalize_modes(provider: str, modes: list[str], model: str = "") -> list[str]:
    is_gemini_3_7_flash = provider == "gemini" and _is_gemini_3_7_flash(model)
    is_grok_4_5 = provider == "responses" and _is_grok_4_5(model)
    is_grok_4_6 = provider == "responses" and _is_grok_4_6(model)
    is_gpt_5_6 = provider == "responses" and _is_gpt_5_6(model)
    allowed = (
        set(_GEMINI_3_7_FLASH_MODES)
        if is_gemini_3_7_flash
        else (
            set(_GROK_4_5_MODES)
            if is_grok_4_5
            else (
                set(_GROK_4_6_MODES)
                if is_grok_4_6
                else (
                    set(_GPT_5_6_MODES)
                    if is_gpt_5_6
                    else ALLOWED_PROVIDER_MODES.get(provider, set())
                )
            )
        )
    )
    ordered_modes: list[str] = []
    seen: set[str] = set()
    mode_aliases = _GPT_5_6_MODE_ALIASES if is_gpt_5_6 else _MODE_ALIASES

    for raw_mode in modes:
        mode = _clean_part(raw_mode).lower()
        mode = mode_aliases.get(mode, mode)
        if mode not in allowed or mode in seen:
            continue
        seen.add(mode)
        ordered_modes.append(mode)

    if not ordered_modes:
        if is_gemini_3_7_flash:
            return list(_GEMINI_3_7_FLASH_MODES)
        if is_grok_4_5:
            return list(_GROK_4_5_MODES)
        if is_grok_4_6:
            return list(_GROK_4_6_MODES)
        if is_gpt_5_6:
            return list(_GPT_5_6_MODES)
        return list(DEFAULT_PROVIDER_MODES.get(provider, []))

    return sorted(ordered_modes, key=lambda mode: THINKING_MODE_ORDER.get(mode, 999))


def _build_response_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 2:
        return None

    display_name = _clean_part(parts[0])
    model_name, thinking_modes = _split_model_and_modes(parts[1])
    thinking_modes = _normalize_modes("responses", thinking_modes, model_name)

    if not display_name or not model_name or not thinking_modes:
        return None

    return {
        "provider": "responses",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": _provider_family(display_name),
        "model": model_name,
        "thinking_modes": thinking_modes,
        "thinking_default": (
            "high"
            if _is_grok_4_5(model_name) or _is_grok_4_6(model_name)
            else thinking_modes[0]
        ),
    }


def _build_anthropic_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 2:
        return None

    display_name = _clean_part(parts[0])
    model_name, thinking_modes = _split_model_and_modes(parts[1])
    family = _provider_family(display_name)
    provider_mode = "deepseek" if family == "deepseek" else "anthropic"
    thinking_modes = _normalize_modes(provider_mode, thinking_modes)

    if not display_name or not model_name or not thinking_modes:
        return None

    return {
        "provider": "anthropic",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": family,
        "model": model_name,
        "thinking_modes": thinking_modes,
        "thinking_default": thinking_modes[0],
    }


def _build_gemini_entry(parts: list[str]) -> Optional[dict[str, Any]]:
    if len(parts) != 2:
        return None

    display_name = _clean_part(parts[0])
    model_name, thinking_modes = _split_model_and_modes(parts[1])
    thinking_modes = _normalize_modes("gemini", thinking_modes, model_name)

    if not display_name or not model_name or not thinking_modes:
        return None

    return {
        "provider": "gemini",
        "display_name": display_name,
        "id": display_name,
        "name": display_name,
        "provider_family": _provider_family(display_name),
        "model": model_name,
        "thinking_modes": thinking_modes,
        "thinking_default": (
            "medium"
            if _is_gemini_3_7_flash(model_name) and "medium" in thinking_modes
            else thinking_modes[0]
        ),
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
            _clean_part(entry.get("instant_model")),
            _clean_part(entry.get("think_model")),
        }
        if target in candidates:
            return entry

    return None
