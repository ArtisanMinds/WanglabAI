"""
Model context window limits configuration.

Hardcoded model-to-context mapping using regex pattern matching.
All models are matched against their stripped ID (routing prefixes removed).
First match wins — order from most specific to least specific.
"""

import re
from typing import Optional, Tuple

# (regex_pattern, max_context_tokens, recommended_context_tokens)
# Active model families: update here when model defaults change.
MODEL_CONTEXT_LIMITS = [
    # Claude family
    (r"claude.*haiku", 200_000, 100_000),   # Claude Haiku 4.5
    (r"claude.*sonnet", 128_000, 64_000),   # Claude Sonnet 4.6
    (r"claude.*opus.*4[-.]8", 64_000, 64_000),  # Claude Opus 4.8
    (r"claude.*opus", 64_000, 64_000),      # Claude Opus 4.6
    # Gemini family
    (r"gemini.*3\.1", 256_000, 128_000),    # Gemini 3.1
    # GPT family
    (r"gpt.*5\.5", 256_000, 128_000),       # gpt-5.5
    (r"gpt.*5\.4", 768_000, 256_000),       # gpt-5.4
    (r"gpt.*5\.2", 256_000, 128_000),       # gpt-5.2
    (r"gpt.*4o", 128_000, 64_000),          # ChatGPT 4o / 4o mini / 4o image
    # DeepSeek
    (r"deepseek", 128_000, 64_000),         # DeepSeek
    # Qwen
    (r"qwen", 128_000, 64_000),             # Qwen
    # GLM
    (r"glm.*5\.2", 128_000, 64_000),        # GLM-5.2 default budget
    (r"glm", 128_000, 64_000),              # GLM
    # Kimi
    (r"kimi", 128_000, 64_000),             # Kimi
    # Default fallback: Grok, Minimax, nano banana, Seedream, etc.
    (r".*", 128_000, 64_000),
]

# Known routing prefixes to strip before pattern matching.
# Only prefixes used by currently active model channels.
ROUTING_PREFIXES = [
    "openai_responses.",
    "claude_messages.",
    "chat_model_integration.",
    "gemini_chat.",
    "grok_chat.",
    "deepseek_chat.",
]

# Compiled patterns for performance
_COMPILED_LIMITS = [(re.compile(p, re.IGNORECASE), mx, rec) for p, mx, rec in MODEL_CONTEXT_LIMITS]


def _coerce_positive_int(value: object) -> Optional[int]:
    try:
        tokens = int(value)
    except (TypeError, ValueError):
        return None
    return tokens if tokens > 0 else None


def strip_routing_prefix(model_id: str) -> str:
    """Strip known routing/channel prefixes from model ID."""
    for prefix in ROUTING_PREFIXES:
        if model_id.startswith(prefix):
            return model_id[len(prefix) :]
    return model_id


def get_context_limits(
    model_id: str, model_meta: Optional[dict] = None
) -> Tuple[int, int]:
    """
    Returns (max_context_tokens, recommended_context_tokens) for a model.
    Checks model_meta overrides first, then falls back to pattern matching.
    """
    # Check model-level overrides from meta
    if model_meta:
        max_ctx = _coerce_positive_int(model_meta.get("max_context_tokens"))
        rec_ctx = _coerce_positive_int(model_meta.get("recommended_context_tokens"))
        if max_ctx:
            if rec_ctx:
                return max_ctx, rec_ctx
            return max_ctx, max_ctx // 2

    # Fallback to regex pattern matching
    clean_id = strip_routing_prefix(model_id).lower()
    for pattern, max_ctx, rec_ctx in _COMPILED_LIMITS:
        if pattern.search(clean_id):
            return max_ctx, rec_ctx
    return 128_000, 64_000
