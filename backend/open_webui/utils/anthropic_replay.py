from __future__ import annotations

from typing import Any, Optional

ANTHROPIC_REPLAY_FIELD = "_anthropic_replay"
ANTHROPIC_REPLAY_OUTPUT_TYPE = "open_webui:anthropic_replay"
ANTHROPIC_STREAM_EVENT_FIELD = "_anthropic_stream_event"
ANTHROPIC_REPLAY_VERSION = 1


def normalize_anthropic_replay(value: Any) -> Optional[dict]:
    """Return the provider blocks that Anthropic requires for a later tool turn."""
    if not isinstance(value, dict):
        return None

    raw_blocks = value.get("thinking_blocks")
    if not isinstance(raw_blocks, list):
        return None

    thinking_blocks: list[dict] = []
    for raw_block in raw_blocks:
        if not isinstance(raw_block, dict):
            continue

        block_type = raw_block.get("type")
        if block_type == "thinking":
            thinking_blocks.append(
                {
                    "type": "thinking",
                    "thinking": str(raw_block.get("thinking") or ""),
                    "signature": str(raw_block.get("signature") or ""),
                }
            )
        elif block_type == "redacted_thinking":
            thinking_blocks.append(
                {
                    "type": "redacted_thinking",
                    "data": str(raw_block.get("data") or ""),
                }
            )

    if not thinking_blocks:
        return None

    replay = {
        "version": ANTHROPIC_REPLAY_VERSION,
        "thinking_blocks": thinking_blocks,
    }

    tool_call_ids = value.get("tool_call_ids")
    if isinstance(tool_call_ids, list):
        replay["tool_call_ids"] = [
            str(tool_call_id)
            for tool_call_id in tool_call_ids
            if str(tool_call_id or "")
        ]

    if "visible_content" in value:
        visible_content = value.get("visible_content")
        replay["visible_content"] = (
            visible_content
            if isinstance(visible_content, (str, list)) or visible_content is None
            else str(visible_content)
        )

    return replay


def make_anthropic_replay(
    thinking_blocks: list[dict],
    *,
    tool_call_ids: Optional[list[str]] = None,
    visible_content: Any = None,
    include_visible_content: bool = False,
) -> Optional[dict]:
    replay: dict[str, Any] = {
        "version": ANTHROPIC_REPLAY_VERSION,
        "thinking_blocks": thinking_blocks,
    }
    if tool_call_ids is not None:
        replay["tool_call_ids"] = tool_call_ids
    if include_visible_content:
        replay["visible_content"] = visible_content
    return normalize_anthropic_replay(replay)


def merge_anthropic_replays(*values: Any) -> Optional[dict]:
    blocks: list[dict] = []
    tool_call_ids: list[str] = []
    visible_content: Any = None
    has_visible_content = False

    for value in values:
        replay = normalize_anthropic_replay(value)
        if replay is None:
            continue
        blocks.extend(replay["thinking_blocks"])
        tool_call_ids.extend(replay.get("tool_call_ids", []))
        if "visible_content" in replay:
            visible_content = replay["visible_content"]
            has_visible_content = True

    return make_anthropic_replay(
        blocks,
        tool_call_ids=list(dict.fromkeys(tool_call_ids)),
        visible_content=visible_content,
        include_visible_content=has_visible_content,
    )


def anthropic_replay_output_item(value: Any) -> Optional[dict]:
    replay = normalize_anthropic_replay(value)
    if replay is None:
        return None
    return {"type": ANTHROPIC_REPLAY_OUTPUT_TYPE, "replay": replay}


def anthropic_replays_from_output(output: Any) -> list[dict]:
    if not isinstance(output, list):
        return []
    replays: list[dict] = []
    for item in output:
        if (
            not isinstance(item, dict)
            or item.get("type") != ANTHROPIC_REPLAY_OUTPUT_TYPE
        ):
            continue
        replay = normalize_anthropic_replay(item.get("replay"))
        if replay is not None:
            replays.append(replay)
    return replays


def strip_anthropic_private_fields(messages: Any) -> None:
    if not isinstance(messages, list):
        return
    for message in messages:
        if isinstance(message, dict):
            message.pop(ANTHROPIC_REPLAY_FIELD, None)
            message.pop(ANTHROPIC_STREAM_EVENT_FIELD, None)
