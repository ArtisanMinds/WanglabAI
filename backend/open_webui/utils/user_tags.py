"""Exact matching on the free-text ``user.user_tags`` field (UI: 分组).

``user_tags`` is not a permission group. One value may list several 分组
separated by the same delimiters the admin billing pages split on; a user
belongs to a 分组 when one of those values equals it exactly.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

import sqlalchemy as sa

USER_TAG_SEPARATORS = re.compile(r"[\n,，;；/|]+")
MAX_USER_TAG_LENGTH = 200


def normalize_user_tag(value: Optional[str]) -> str:
    return (value or "").strip()


def split_user_tags(value: Optional[str]) -> set[str]:
    raw = value or ""
    tags = {part.strip() for part in USER_TAG_SEPARATORS.split(raw) if part.strip()}
    if raw.strip():
        tags.add(raw.strip())
    return tags


def has_user_tag(value: Optional[str], tag: str) -> bool:
    tag = normalize_user_tag(tag)
    return bool(tag) and tag in split_user_tags(value)


def _like_pattern(tag: str) -> str:
    escaped = tag.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def find_users_with_tag(db, tag: str, user_ids: Optional[Iterable[str]] = None) -> list:
    """Rows (id, name, email, user_tags) whose 分组 equals ``tag`` exactly."""
    from open_webui.models.users import User

    tag = normalize_user_tag(tag)
    if not tag:
        return []
    query = db.query(User.id, User.name, User.email, User.user_tags).filter(
        User.user_tags.isnot(None),
        User.user_tags.like(_like_pattern(tag), escape="\\"),
    )
    if user_ids is not None:
        query = query.filter(User.id.in_(list(user_ids)))
    rows = query.order_by(User.name, User.id).all()
    return [row for row in rows if has_user_tag(row.user_tags, tag)]


def replace_user_tag(value: Optional[str], old: str, new: str) -> str:
    """Replace the 分组 equal to ``old`` with ``new``, keeping the others and their separators."""
    raw = value or ""
    if raw.strip() == old:
        return new
    parts = re.split(f"({USER_TAG_SEPARATORS.pattern})", raw)
    return "".join(part.replace(old, new, 1) if index % 2 == 0 and part.strip() == old else part
                   for index, part in enumerate(parts))
