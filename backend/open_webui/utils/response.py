from numbers import Number


def _first_token_count(*values) -> int | None:
    for value in values:
        if value is not None:
            return int(value or 0)
    return None


def _usage_detail(usage: dict, key: str) -> dict:
    value = usage.get(key)
    return value if isinstance(value, dict) else {}


def normalize_usage(usage: dict) -> dict:
    """Normalize provider usage into disjoint input, cache, and output buckets."""
    if not usage:
        return {}

    # DSH's native ``TokenUsage`` wire and session projection use camelCase
    # disjoint input/cache buckets. Most OpenAI-compatible payloads use
    # snake_case where ``input_tokens``/``prompt_tokens`` include cache hits,
    # so remember which shape we received before projecting both into the
    # canonical WangH buckets below.  This lets legacy middleware and credit
    # models consume a DSH event without estimating or double-counting input.
    dsh_native_input = (
        any(key in usage for key in ("inputTokens", "uncachedInputTokens"))
        and not any(
            key in usage
            for key in (
                "input_tokens",
                "prompt_tokens",
                "promptTokens",
                "promptTokenCount",
                "prompt_token_count",
                "prompt_eval_count",
                "prompt_n",
            )
        )
    )

    prompt_details = _usage_detail(usage, "prompt_tokens_details")
    input_details = _usage_detail(usage, "input_tokens_details")
    completion_details = _usage_detail(usage, "completion_tokens_details")
    output_details = _usage_detail(usage, "output_tokens_details")

    input_tokens = _first_token_count(
        usage.get("input_tokens"),
        usage.get("prompt_tokens"),
        usage.get("inputTokens"),
        usage.get("uncachedInputTokens"),
        usage.get("promptTokens"),
        usage.get("promptTokenCount"),
        usage.get("prompt_token_count"),
        usage.get("prompt_eval_count"),
        usage.get("prompt_n"),
    )
    input_tokens = input_tokens or 0

    reasoning_tokens = _first_token_count(
        usage.get("reasoning_tokens"),
        usage.get("reasoningTokens"),
        completion_details.get("reasoning_tokens"),
        output_details.get("reasoning_tokens"),
        usage.get("thoughtsTokenCount"),
        usage.get("thoughts_token_count"),
    )
    reasoning_tokens = reasoning_tokens or 0

    output_tokens = _first_token_count(
        usage.get("output_tokens"),
        usage.get("completion_tokens"),
        usage.get("outputTokens"),
        usage.get("completionTokens"),
        usage.get("eval_count"),
        usage.get("predicted_n"),
    )
    if output_tokens is None:
        candidates_tokens = _first_token_count(
            usage.get("candidatesTokenCount"),
            usage.get("candidates_token_count"),
        )
        # Raw Gemini usage reports thought tokens beside candidate tokens,
        # while DSH's native ``outputTokens`` already includes reasoning.  Add
        # reasoning only for this raw-provider fallback so both shapes project
        # to DSH's inclusive output bucket exactly once.
        output_tokens = (
            (candidates_tokens or 0) + reasoning_tokens
            if candidates_tokens is not None
            else None
        )
    output_tokens = output_tokens or 0

    cache_read_tokens = _first_token_count(
        usage.get("cache_read_tokens"),
        usage.get("cacheReadTokens"),
        usage.get("cache_read_input_tokens"),
        usage.get("cacheReadInputTokens"),
        prompt_details.get("cached_tokens"),
        input_details.get("cached_tokens"),
        usage.get("prompt_cache_hit_tokens"),
        usage.get("cachedContentTokenCount"),
        usage.get("cached_content_token_count"),
    )
    cache_read_tokens = cache_read_tokens or 0
    cache_write_tokens = _first_token_count(
        usage.get("cache_write_tokens"),
        usage.get("cacheWriteTokens"),
        usage.get("cache_creation_input_tokens"),
        usage.get("cacheCreationInputTokens"),
        prompt_details.get("cache_write_tokens"),
        prompt_details.get("cached_tokens_write"),
        input_details.get("cache_write_tokens"),
        input_details.get("cached_tokens_write"),
    )
    cache_write_tokens = cache_write_tokens or 0

    explicit_uncached_input = _first_token_count(
        usage.get("uncached_input_tokens"),
        usage.get("uncachedInputTokens"),
    )
    anthropic_input_is_uncached = any(
        key in usage
        for key in ("cache_read_input_tokens", "cache_creation_input_tokens")
    )
    if explicit_uncached_input is not None:
        uncached_input_tokens = explicit_uncached_input
    elif dsh_native_input:
        # DSH already reports this as the uncached portion.  Do not subtract
        # cache buckets a second time.
        uncached_input_tokens = input_tokens
    elif anthropic_input_is_uncached:
        uncached_input_tokens = input_tokens
    else:
        uncached_input_tokens = max(
            0, input_tokens - cache_read_tokens - cache_write_tokens
        )

    reported_total_tokens = _first_token_count(
        usage.get("total_tokens"),
        usage.get("totalTokens"),
        usage.get("totalTokenCount"),
        usage.get("total_token_count"),
    )

    canonical_input_tokens = (
        input_tokens + cache_read_tokens + cache_write_tokens
        if dsh_native_input
        else input_tokens
    )
    result = dict(usage)
    result["input_tokens"] = canonical_input_tokens
    result["output_tokens"] = output_tokens
    # Keep the OpenAI-compatible aliases available for callers that still
    # consume ``prompt_tokens``/``completion_tokens``.  These are direct
    # projections of the provider's input/output buckets; they are not a
    # synthesized total and do not affect whether ``total_tokens`` is present.
    result["prompt_tokens"] = canonical_input_tokens
    result["completion_tokens"] = output_tokens
    # A total is an upstream accounting field, not a value we are allowed to
    # infer from the disjoint buckets.  Keeping this key absent is important:
    # callers use its presence to distinguish provider accounting from a
    # locally-derived price estimate.
    if reported_total_tokens is not None:
        result["total_tokens"] = reported_total_tokens
    else:
        result.pop("total_tokens", None)
    result["uncached_input_tokens"] = uncached_input_tokens
    result["cache_read_tokens"] = cache_read_tokens
    result["cache_write_tokens"] = cache_write_tokens
    result["reasoning_tokens"] = reasoning_tokens
    return result


USAGE_TOKEN_KEYS = {
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
}

USAGE_COST_KEYS = {
    "cost",
    "total_cost",
    "input_cost",
    "output_cost",
    "prompt_cost",
    "completion_cost",
    "total_price",
    "cost_in_usd_ticks",
}

USAGE_SUMMABLE_KEYS = USAGE_TOKEN_KEYS | USAGE_COST_KEYS

USAGE_DETAIL_KEYS = {
    "prompt_tokens_details",
    "completion_tokens_details",
    "input_tokens_details",
    "output_tokens_details",
}


def _is_numeric_usage_value(value) -> bool:
    return isinstance(value, Number) and not isinstance(value, bool)


def _merge_numeric_usage_map(current: dict | None, incoming: dict | None) -> dict:
    current = current or {}
    incoming = incoming or {}
    result = {**current, **incoming}

    for key in set(current) | set(incoming):
        current_value = current.get(key, 0)
        incoming_value = incoming.get(key, 0)
        if isinstance(current_value, dict) or isinstance(incoming_value, dict):
            result[key] = _merge_numeric_usage_map(
                current_value if isinstance(current_value, dict) else {},
                incoming_value if isinstance(incoming_value, dict) else {},
            )
        elif _is_numeric_usage_value(current_value) or _is_numeric_usage_value(
            incoming_value
        ):
            result[key] = (
                current_value if _is_numeric_usage_value(current_value) else 0
            ) + (incoming_value if _is_numeric_usage_value(incoming_value) else 0)

    return result


def merge_usage(current: dict | None, incoming: dict | None) -> dict:
    """Merge usage from separate model calls into cumulative totals."""
    current_usage = normalize_usage(current or {}) if current else {}
    incoming_usage = normalize_usage(incoming or {}) if incoming else {}

    if not incoming_usage:
        return current_usage
    if not current_usage:
        return incoming_usage

    result = {**current_usage, **incoming_usage}

    # Every canonical bucket is additive across provider calls.  A reported
    # total is different: if either call omitted it, the cumulative total is
    # incomplete and must remain absent instead of being synthesized.
    for key in USAGE_SUMMABLE_KEYS - {"total_tokens"}:
        if key in current_usage or key in incoming_usage:
            current_value = current_usage.get(key, 0)
            incoming_value = incoming_usage.get(key, 0)
            if _is_numeric_usage_value(current_value) or _is_numeric_usage_value(
                incoming_value
            ):
                result[key] = (
                    current_value if _is_numeric_usage_value(current_value) else 0
                ) + (incoming_value if _is_numeric_usage_value(incoming_value) else 0)

    if "total_tokens" in current_usage and "total_tokens" in incoming_usage:
        current_total = current_usage["total_tokens"]
        incoming_total = incoming_usage["total_tokens"]
        if _is_numeric_usage_value(current_total) and _is_numeric_usage_value(
            incoming_total
        ):
            result["total_tokens"] = current_total + incoming_total
        else:
            result.pop("total_tokens", None)
    else:
        result.pop("total_tokens", None)

    for key in USAGE_DETAIL_KEYS:
        if isinstance(current_usage.get(key), dict) or isinstance(
            incoming_usage.get(key), dict
        ):
            result[key] = _merge_numeric_usage_map(
                (
                    current_usage.get(key)
                    if isinstance(current_usage.get(key), dict)
                    else {}
                ),
                (
                    incoming_usage.get(key)
                    if isinstance(incoming_usage.get(key), dict)
                    else {}
                ),
            )

    current_prompt = current_usage.get(
        "prompt_tokens", current_usage.get("input_tokens", 0)
    )
    incoming_prompt = incoming_usage.get(
        "prompt_tokens", incoming_usage.get("input_tokens", 0)
    )
    current_completion = current_usage.get(
        "completion_tokens", current_usage.get("output_tokens", 0)
    )
    incoming_completion = incoming_usage.get(
        "completion_tokens", incoming_usage.get("output_tokens", 0)
    )
    result["prompt_tokens"] = (
        current_prompt if _is_numeric_usage_value(current_prompt) else 0
    ) + (incoming_prompt if _is_numeric_usage_value(incoming_prompt) else 0)
    result["completion_tokens"] = (
        current_completion if _is_numeric_usage_value(current_completion) else 0
    ) + (incoming_completion if _is_numeric_usage_value(incoming_completion) else 0)

    return result
