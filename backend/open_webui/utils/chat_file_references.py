"""File references in saved chat JSON, including imported and native images."""

import re
from urllib.parse import unquote

_FILE_URL = re.compile(r"/api/v1/files/([^/\s\"'<>?#)]+)/content(?:[/\s\"'<>?#)]|$)")


def chat_file_references(payload: dict) -> dict[str, str | None]:
    references = {}
    pending = [(payload, None, False)]
    while pending:
        value, message_id, descriptor = pending.pop()
        if isinstance(value, dict):
            if value.get("role") and value.get("id"):
                message_id = str(value["id"])
            if descriptor and value.get("type") != "collection":
                file_id = value.get("id") or value.get("file_id")
                if isinstance(file_id, str):
                    references.setdefault(file_id, message_id)
            for key, child in value.items():
                if key in {"files", "attachments", "file"}:
                    pending.append((child, message_id, True))
                elif key not in {"id", "parentId", "childrenIds"}:
                    pending.append((child, message_id, False))
        elif isinstance(value, list):
            pending.extend((child, message_id, descriptor) for child in value)
        elif isinstance(value, str):
            if value.startswith("openwebui:"):
                file_id = value.rsplit(":", 1)[-1]
                if file_id:
                    references.setdefault(file_id, message_id)
            if "/api/v1/files/" in value:
                for match in _FILE_URL.finditer(value):
                    references.setdefault(unquote(match[1]), message_id)
    return references
