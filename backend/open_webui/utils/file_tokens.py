from __future__ import annotations

from typing import Any, Optional


DEFAULT_IMAGE_TOKEN_ESTIMATE = 765


def _nested_get(obj: Any, *path: str) -> Any:
    current = obj
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def get_attachment_content_type(file_item: Any) -> str:
    for path in (
        ("content_type",),
        ("meta", "content_type"),
        ("file", "content_type"),
        ("file", "meta", "content_type"),
    ):
        value = _nested_get(file_item, *path)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def get_attachment_size(file_item: Any) -> int:
    for path in (
        ("size",),
        ("meta", "size"),
        ("file", "size"),
        ("file", "meta", "size"),
    ):
        value = _nested_get(file_item, *path)
        try:
            size = int(value)
        except Exception:
            size = 0
        if size > 0:
            return size
    return 0


def estimate_stored_file_tokens(file_item: Any) -> int:
    if not isinstance(file_item, dict):
        return 0

    for path in (
        ("estimated_tokens",),
        ("data", "estimated_tokens"),
        ("file", "data", "estimated_tokens"),
    ):
        value = _nested_get(file_item, *path)
        try:
            tokens = int(value)
        except Exception:
            tokens = 0
        if tokens > 0:
            return tokens

    content_type = get_attachment_content_type(file_item).lower()
    if content_type.startswith("image/"):
        return DEFAULT_IMAGE_TOKEN_ESTIMATE

    return 0


def estimate_files_token_budget(files: Optional[list[dict]]) -> int:
    total = 0
    for file_item in files or []:
        total += estimate_stored_file_tokens(file_item)
    return total
