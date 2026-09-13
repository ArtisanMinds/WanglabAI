"""Literal conversation queries shared by SQL and native session search."""

import re
from dataclasses import dataclass


FILTER_PREFIXES = ("tag:", "folder:", "pinned:", "archived:", "shared:")


@dataclass(frozen=True)
class ChatSearchQuery:
    phrase: str
    terms: tuple[str, ...]
    filters: tuple[str, ...]

    def values(self, prefix: str) -> list[str]:
        return [word[len(prefix):] for word in self.filters if word.startswith(prefix)]

    def flag(self, prefix: str, default=None):
        values = self.values(prefix)
        if "true" in values:
            return True
        if "false" in values:
            return False
        return default


def parse_chat_search(value: str) -> ChatSearchQuery:
    words = value.replace("\x00", "").strip().split()
    filters = tuple(word.lower() for word in words if word.lower().startswith(FILTER_PREFIXES))
    content = [word for word in words if not word.lower().startswith(FILTER_PREFIXES)]
    return ChatSearchQuery(" ".join(content), tuple(dict.fromkeys(content)), filters)


def literal_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def chat_search_snippet(payload: dict, query: ChatSearchQuery, max_length: int = 240) -> str | None:
    history = payload.get("history") or {}
    messages = history.get("messages") if isinstance(history, dict) else None
    if not messages:
        messages = payload.get("messages") or []
    if isinstance(messages, dict):
        messages = messages.values()
    needles = [query.phrase, *query.terms] if query.phrase else []
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = " ".join(
                item["text"] for item in content
                if isinstance(item, dict) and isinstance(item.get("text"), str)
            )
        if not isinstance(content, str):
            continue
        for needle in needles:
            match = re.search(re.escape(needle), content, re.IGNORECASE)
            if match:
                start = max(0, match.start() - 70)
                end = min(len(content), max(start + max_length, match.end()))
                excerpt = " ".join(content[start:end].split())
                return f'{"..." if start else ""}{excerpt}{"..." if end < len(content) else ""}'
    return None
