"""
Context budget preflight checker.

Two-stage approach:
  Stage 1: Before source injection — truncate file/source content to fit budget.
  Stage 2: After source injection — verify final messages fit, trim history if needed.
"""

import logging
from typing import List, Tuple, Dict, Any

from open_webui.utils.context_limits import get_context_limits

log = logging.getLogger(__name__)

# Reserve tokens for model completion output
DEFAULT_COMPLETION_BUDGET = 8192


def _get_encoder(model_id: str):
    """Get a tiktoken encoder, reusing the Calculator from usage.py."""
    try:
        from open_webui.utils.credit.usage import calculator

        return calculator.get_encoder(model_id)
    except Exception:
        import tiktoken

        try:
            return tiktoken.encoding_for_model("gpt-4o")
        except Exception:
            return tiktoken.get_encoding("cl100k_base")


def estimate_message_tokens(messages: list, model_id: str) -> int:
    """
    Estimate total tokens in a messages list using tiktoken.
    Only counts text content (not image tokens).
    """
    encoder = _get_encoder(model_id)
    total = 0
    for msg in messages:
        content = msg.get("content", "")
        if isinstance(content, str):
            total += len(encoder.encode(content or ""))
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") == "text":
                        total += len(encoder.encode(item.get("text", "")))
                    elif item.get("type") == "image_url":
                        # Rough estimate for images: ~85 tokens for low-res, ~765 for high-res
                        total += 765
    return total


def truncate_sources(
    model_id: str,
    messages: list,
    sources: list,
) -> list:
    """
    Stage 1: Truncate file/source content to fit within the model's context budget.

    Calculates: budget = max_context - completion_budget - existing_message_tokens
    Then allocates the remaining budget to source documents, truncating as needed.

    Returns the (possibly truncated) sources list.
    """
    max_ctx, _ = get_context_limits(model_id)
    completion_budget = DEFAULT_COMPLETION_BUDGET

    # Estimate current message tokens (without sources)
    msg_tokens = estimate_message_tokens(messages, model_id)

    # Budget available for sources
    source_budget = max(0, max_ctx - completion_budget - msg_tokens)

    if source_budget <= 0:
        log.warning(
            "Context budget exhausted before sources: msg_tokens=%d, max=%d. Dropping all sources.",
            msg_tokens,
            max_ctx,
        )
        return []

    if not sources:
        return sources

    encoder = _get_encoder(model_id)
    used = 0
    result = []

    for source in sources:
        docs = source.get("document", [])
        if not docs:
            result.append(source)
            continue

        source_copy = {**source}
        new_docs = []

        doc_list = docs if isinstance(docs, list) else [docs]
        for doc in doc_list:
            doc_text = doc if isinstance(doc, str) else str(doc)
            doc_tokens = len(encoder.encode(doc_text))
            remaining = source_budget - used

            if remaining <= 0:
                break

            if doc_tokens <= remaining:
                new_docs.append(doc)
                used += doc_tokens
            else:
                # Truncate this document to fit
                encoded = encoder.encode(doc_text)[:remaining]
                truncated_text = encoder.decode(encoded)
                new_docs.append(
                    truncated_text + "\n[...content truncated due to context limit...]"
                )
                used += remaining

        source_copy["document"] = new_docs
        result.append(source_copy)

    if used > 0:
        log.info(
            "Source budget: %d/%d tokens used (model=%s, msg_tokens=%d)",
            used,
            source_budget,
            model_id,
            msg_tokens,
        )

    return result


def verify_and_trim_messages(
    model_id: str,
    messages: list,
) -> Dict[str, Any]:
    """
    Stage 2: After source injection, verify final messages fit within
    the model's context window. If not, trim oldest non-system messages.

    Returns a dict with:
      - messages: the (possibly trimmed) messages list
      - max_context: model max context
      - recommended_context: model recommended context
      - estimated_tokens: final estimated tokens
      - truncated: whether any trimming happened
    """
    max_ctx, rec_ctx = get_context_limits(model_id)
    completion_budget = DEFAULT_COMPLETION_BUDGET
    hard_limit = max(0, max_ctx - completion_budget)

    final_tokens = estimate_message_tokens(messages, model_id)

    result = {
        "messages": messages,
        "max_context": max_ctx,
        "recommended_context": rec_ctx,
        "estimated_tokens": final_tokens,
        "truncated": False,
    }

    if final_tokens <= hard_limit:
        return result

    # Need to trim: keep system messages + last user message, trim from oldest
    log.warning(
        "Context overflow: %d tokens > %d hard limit (model=%s). Trimming messages.",
        final_tokens,
        hard_limit,
        model_id,
    )

    system_msgs = [m for m in messages if m.get("role") == "system"]
    other_msgs = [m for m in messages if m.get("role") != "system"]

    if not other_msgs:
        result["estimated_tokens"] = final_tokens
        return result

    # Always keep the last message (user's current input)
    last_msg = other_msgs[-1]
    middle_msgs = other_msgs[:-1]

    # Start with system + last message
    trimmed = system_msgs + [last_msg]
    current_tokens = estimate_message_tokens(trimmed, model_id)

    # Add messages from most recent backward until budget is reached
    kept_middle = []
    for msg in reversed(middle_msgs):
        msg_tokens = estimate_message_tokens([msg], model_id)
        if current_tokens + msg_tokens <= int(hard_limit * 0.95):  # 5% safety margin
            kept_middle.insert(0, msg)
            current_tokens += msg_tokens
        else:
            break

    trimmed = system_msgs + kept_middle + [last_msg]
    result["messages"] = trimmed
    result["estimated_tokens"] = current_tokens
    result["truncated"] = True

    log.info(
        "Trimmed from %d to %d messages, %d -> %d tokens",
        len(messages),
        len(trimmed),
        final_tokens,
        current_tokens,
    )

    return result
