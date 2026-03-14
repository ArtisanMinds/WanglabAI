"""
Model context window limits configuration.

Hardcoded model-to-context mapping using regex pattern matching.
All models are matched against their stripped ID (routing prefixes removed).
First match wins — order from most specific to least specific.
"""

import re
from typing import Tuple

# (regex_pattern, max_context_tokens, recommended_context_tokens)
MODEL_CONTEXT_LIMITS = [
    # Claude family
    (r"claude.*haiku", 200_000, 100_000),
    (r"claude.*sonnet", 128_000, 64_000),
    (r"claude.*opus", 50_000, 50_000),
    # Gemini family
    (r"gemini.*3\.1", 256_000, 128_000),
    (r"gemini.*2\.5", 512_000, 256_000),
    # GPT family
    (r"gpt.*5\.4", 768_000, 256_000),
    (r"gpt.*5\.2", 256_000, 128_000),
    (r"gpt.*5\.1", 256_000, 128_000),
    (r"gpt.*5", 256_000, 128_000),
    (r"gpt.*4\.1", 128_000, 64_000),
    (r"gpt.*4o", 128_000, 64_000),
    # o-series
    (r"o3", 200_000, 100_000),
    (r"o4", 200_000, 100_000),
    # Grok
    (r"grok.*4", 256_000, 128_000),
    (r"grok.*3", 131_000, 64_000),
    # DeepSeek
    (r"deepseek", 128_000, 64_000),
    # Qwen
    (r"qwen", 128_000, 64_000),
    # GLM
    (r"glm", 128_000, 64_000),
    # Kimi
    (r"kimi", 128_000, 64_000),
    # Default fallback (always last)
    (r".*", 128_000, 64_000),
]

# Known routing prefixes to strip before pattern matching.
# These are channel/provider prefixes used internally.
ROUTING_PREFIXES = [
    "reverse.",
    "server2.",
    "S3.",
    "s3.",
    "TBAI.",
    "tbai.",
    "B4U.",
    "b4u.",
    "x666.",
    "hlwy.",
    "kkyyxx.",
    "xmdbd.",
    "sdwfger.",
    "xiangcao.",
    "aioec.",
    "aiapi.",
    "privnode.",
    "gyapi.",
    "V.",
    "elysia.",
    "baozi.",
    "ThatAPI.",
    "net-",
    "asdasd.",
    "openai_deepresearch.",
    "openai_responses.",
    "openai_image_generation.",
    "claude_messages.",
    "chat_model_integration.",
    "gemini_chat.",
    "grok_chat.",
    "deepseek_chat.",
]

# Compiled patterns for performance
_COMPILED_LIMITS = [(re.compile(p, re.IGNORECASE), mx, rec) for p, mx, rec in MODEL_CONTEXT_LIMITS]


def strip_routing_prefix(model_id: str) -> str:
    """Strip known routing/channel prefixes from model ID."""
    for prefix in ROUTING_PREFIXES:
        if model_id.startswith(prefix):
            return model_id[len(prefix) :]
    return model_id


def get_context_limits(model_id: str) -> Tuple[int, int]:
    """
    Returns (max_context_tokens, recommended_context_tokens) for a model.
    Uses pattern matching on the stripped, lowercased model ID.
    """
    clean_id = strip_routing_prefix(model_id).lower()
    for pattern, max_ctx, rec_ctx in _COMPILED_LIMITS:
        if pattern.search(clean_id):
            return max_ctx, rec_ctx
    return 128_000, 64_000
