"""Shared naming for independently saved conversation branches."""

import re
from collections.abc import Iterable


def next_branch_title(
    source_title: str, existing_titles: Iterable[str], source_is_branch: bool = False
) -> str:
    base_title = source_title.strip() or "New Chat"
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
