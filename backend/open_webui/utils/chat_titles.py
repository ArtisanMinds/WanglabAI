"""Shared naming for independently saved conversation branches."""

import re
from collections.abc import Iterable


# Titles that mean "not named yet"; auto titling replaces only these.
PLACEHOLDER_CHAT_TITLES = frozenset({"", "New Chat", "New Conversation", "\u65b0\u5bf9\u8bdd"})


def next_branch_title(
    source_title: str, existing_titles: Iterable[str], source_is_branch: bool = False
) -> str:
    # A branch of an unnamed chat stays unnamed, so its first answer names it.
    if source_title.strip() in PLACEHOLDER_CHAT_TITLES:
        return "New Chat"
    return numbered_branch_title(source_title, existing_titles, source_is_branch=source_is_branch)


def numbered_branch_title(source_title: str, existing_titles: Iterable[str], *, source_is_branch: bool) -> str:
    base_title = source_title.strip()
    if source_is_branch:
        base_title = re.sub(
            r"(?:\s+-\s+(?:\(\d+\)|branch|\u5206\u652f))+$", "", base_title,
            flags=re.IGNORECASE,
        ).strip() or base_title
    pattern = re.compile(rf"^{re.escape(base_title)} - \((\d+)\)$")
    number = max(
        (int(match.group(1)) for title in existing_titles if (match := pattern.fullmatch(title))),
        default=0,
    ) + 1
    return f"{base_title} - ({number})"
