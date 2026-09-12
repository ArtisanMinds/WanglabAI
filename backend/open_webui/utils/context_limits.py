from typing import Optional, Tuple

DEFAULT_MAX_CONTEXT_TOKENS = 256_000
DEFAULT_COMPACTION_THRESHOLD_TOKENS = 220_000

ROUTING_PREFIXES = [
    "openai_responses.",
    "claude_messages.",
    "chat_model_integration.",
    "gemini_chat.",
    "grok_chat.",
    "deepseek_chat.",
]

def _coerce_positive_int(value: object) -> Optional[int]:
    try:
        tokens = int(value)
    except (TypeError, ValueError):
        return None
    return tokens if tokens > 0 else None


def strip_routing_prefix(model_id: str) -> str:
    for prefix in ROUTING_PREFIXES:
        if model_id.startswith(prefix):
            return model_id[len(prefix) :]
    return model_id


def get_context_limits(
    model_id: str, model_meta: Optional[dict] = None
) -> Tuple[int, int]:
    meta = model_meta or {}
    maximum = (
        _coerce_positive_int(meta.get("max_context_tokens")) or DEFAULT_MAX_CONTEXT_TOKENS
    )
    threshold = _coerce_positive_int(
        meta.get("compaction_threshold_tokens", meta.get("recommended_context_tokens"))
    )
    if threshold is None or threshold >= maximum:
        threshold = min(DEFAULT_COMPACTION_THRESHOLD_TOKENS, maximum * 220 // 256)
    return maximum, threshold


def apply_output_limits(payload: dict, model_meta: dict) -> None:
    """Apply administrator output capacity while preserving smaller explicit task budgets."""
    maximum = _coerce_positive_int(model_meta.get("max_output_tokens"))
    fields = [
        key for key in ("max_tokens", "max_completion_tokens", "max_output_tokens")
        if payload.get(key) is not None
    ]
    if fields:
        if maximum is not None:
            for key in fields:
                value = _coerce_positive_int(payload[key])
                if value is not None:
                    payload[key] = min(value, maximum)
    elif maximum is not None:
        payload["max_tokens"] = maximum
