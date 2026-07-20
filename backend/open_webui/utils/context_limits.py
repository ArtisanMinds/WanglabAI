from typing import Optional, Tuple

DEFAULT_MAX_CONTEXT_TOKENS = 128_000
DEFAULT_RECOMMENDED_CONTEXT_TOKENS = 64_000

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
    if model_meta:
        max_ctx = _coerce_positive_int(model_meta.get("max_context_tokens"))
        rec_ctx = _coerce_positive_int(model_meta.get("recommended_context_tokens"))
        if max_ctx:
            if rec_ctx:
                return max_ctx, min(rec_ctx, max_ctx)
            return max_ctx, max_ctx // 2

    return DEFAULT_MAX_CONTEXT_TOKENS, DEFAULT_RECOMMENDED_CONTEXT_TOKENS
