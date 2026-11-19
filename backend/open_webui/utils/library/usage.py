"""Accumulate actual model receipts for the Library's shared usage footer."""

import math


def _number(value):
    try:
        result = float(value)
        return max(0, result) if math.isfinite(result) else 0
    except (TypeError, ValueError):
        return 0


def add_receipt(total: dict, receipt: dict):
    usage = receipt.get("usage") or {}
    input_tokens = _number(usage.get("prompt_tokens", usage.get("input_tokens", 0)))
    output_tokens = _number(usage.get("completion_tokens", usage.get("output_tokens", 0)))
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    cache_read = _number(usage.get("cache_read_tokens", usage.get("cache_read_input_tokens",
                         usage.get("prompt_cache_hit_tokens", details.get("cached_tokens", 0)))))
    # Anthropic-native input excludes cache reads/writes; OpenAI-compatible input includes them.
    if "prompt_tokens" not in usage and "cache_read_input_tokens" in usage:
        input_tokens += cache_read + _number(usage.get("cache_creation_input_tokens"))
    for key, value in {"model_calls": 1, "input_tokens": input_tokens, "output_tokens": output_tokens,
                       "cache_read_tokens": min(input_tokens, cache_read),
                       "total_tokens": _number(usage.get("total_tokens")) or input_tokens + output_tokens}.items():
        total[key] = total.get(key, 0) + int(value)
