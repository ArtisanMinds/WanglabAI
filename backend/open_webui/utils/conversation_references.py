"""`@` references to the user's other conversations inside one folder tree.

Shared DSH workers serve every account and keep the native session-reference
resolver disabled. WangH therefore owns both halves: it offers only the
owner's conversations in the current folder and its subfolders, and at prompt
admission it replaces each authorized mention with a bounded transcript that
becomes part of the logged user message. Any other referenced id rejects the
prompt.
"""

import base64
import json
import re
from dataclasses import dataclass

from sqlalchemy import or_

from open_webui.internal.db import get_db
from open_webui.models.chats import Chat
from open_webui.models.folders import Folders

SESSION_REFERENCE_SCHEME = "dsh-session:"
# Same grammar as DSH's parseSessionReferenceText: Markdown mentions and bare URIs.
_MENTION = re.compile(r"@\[((?:\\.|[^\\\]])*)\]\((dsh-session:[^\s)]*)\)|(dsh-session:[A-Za-z0-9_-]+)")
CANDIDATE_LIMIT = 50
MAX_REFERENCES = 3
MAX_TRANSCRIPT_CHARS = 24_000
MAX_TRANSCRIPT_MESSAGES = 40
CONTEXT_TAG = "wangh-referenced-conversation"


class ConversationReferenceError(ValueError):
    """A prompt names a conversation it may not read, or one too many."""


@dataclass(frozen=True)
class ReferenceTarget:
    chat_id: str
    title: str
    created_at: int
    updated_at: int


def encode_reference_uri(chat_id: str) -> str:
    payload = json.dumps(chat_id, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return SESSION_REFERENCE_SCHEME + base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_reference_uri(uri: str) -> str | None:
    if not uri.startswith(SESSION_REFERENCE_SCHEME):
        return None
    payload = uri[len(SESSION_REFERENCE_SCHEME):]
    if not payload or not re.fullmatch(r"[A-Za-z0-9_-]+", payload):
        return None
    try:
        value = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(value, str) or encode_reference_uri(value) != uri:
        return None
    return value


def format_reference_mention(chat_id: str, label: str) -> str:
    escaped = re.sub(r"[\\\]]", lambda match: "\\" + match.group(0), label)
    return f"@[{escaped}]({encode_reference_uri(chat_id)})"


def _unescape(label: str) -> str:
    return re.sub(r"\\(.)", r"\1", label)


def folder_subtree_ids(user_id: str, folder_id: str) -> set[str]:
    folders = Folders.get_folders_by_user_id(user_id) or []
    children: dict[str | None, list[str]] = {}
    for folder in folders:
        children.setdefault(getattr(folder, "parent_id", None), []).append(str(folder.id))
    if not any(str(folder.id) == folder_id for folder in folders):
        return set()
    found, pending = set(), [folder_id]
    while pending:
        current = pending.pop()
        if current in found:
            continue
        found.add(current)
        pending.extend(children.get(current, []))
    return found


def reference_targets(user_id: str, chat_id: str, folder_id: str | None, query: str = "",
                      *, limit: int = CANDIDATE_LIMIT, ids: set[str] | None = None) -> list[ReferenceTarget]:
    """Return the owner's other conversations in this folder and its subfolders."""
    if not folder_id:
        return []
    folders = folder_subtree_ids(user_id, str(folder_id))
    if not folders:
        return []
    with get_db() as db:
        rows = db.query(Chat.id, Chat.title, Chat.created_at, Chat.updated_at).filter(
            Chat.user_id == str(user_id),
            Chat.folder_id.in_(folders),
            Chat.id != str(chat_id),
            or_(Chat.archived.is_(False), Chat.archived.is_(None)),
        )
        if ids is not None:
            rows = rows.filter(Chat.id.in_(ids))
        needle = query.strip().casefold()
        result = []
        for row in rows.order_by(Chat.updated_at.desc(), Chat.id).limit(2000):
            title = row.title or "New Chat"
            if needle and needle not in title.casefold():
                continue
            result.append(ReferenceTarget(str(row.id), title, int(row.created_at or 0), int(row.updated_at or 0)))
            if len(result) >= limit:
                break
        return result


def reference_candidates(user_id: str, chat_id: str, folder_id: str | None, query: str) -> list[dict]:
    """Project targets as DSH session-reference candidates."""
    return [{
        "sessionId": target.chat_id,
        "label": target.title,
        "sameWorkspace": True,
        "createdAt": target.created_at * 1000,
        "mention": format_reference_mention(target.chat_id, target.title),
    } for target in reference_targets(user_id, chat_id, folder_id, query)]


def referenced_ids(content: list[dict]) -> list[str]:
    """Return referenced conversation ids in order; malformed URIs are rejected."""
    found: list[str] = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
            continue
        for match in _MENTION.finditer(block["text"]):
            target = decode_reference_uri(match.group(2) or match.group(3))
            if target is None:
                raise ConversationReferenceError("The referenced conversation is invalid")
            if target not in found:
                found.append(target)
    return found


def strip_reference_mentions(content: list[dict], titles: dict[str, str]) -> list[dict]:
    """Replace canonical mentions with readable `@title` text."""
    def readable(match: re.Match) -> str:
        target = decode_reference_uri(match.group(2) or match.group(3)) or ""
        label = _unescape(match.group(1)) if match.group(1) is not None else titles.get(target, target)
        return f"@{label}"

    return [
        {**block, "text": _MENTION.sub(readable, block["text"])}
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        else block
        for block in content
    ]


def render_transcript(title: str, messages: list[dict]) -> str:
    """Bound one conversation to its latest visible text, newest kept."""
    lines: list[str] = []
    used = 0
    for message in reversed(messages[-MAX_TRANSCRIPT_MESSAGES:]):
        role = message.get("role")
        text = str(message.get("content") or "").strip()
        if role not in {"user", "assistant"} or not text:
            continue
        line = f"{role}: {text}"
        if used + len(line) > MAX_TRANSCRIPT_CHARS:
            remaining = MAX_TRANSCRIPT_CHARS - used
            if remaining > 200:
                lines.append(f"{role}: …{text[-(remaining - len(role) - 4):]}")
            break
        lines.append(line)
        used += len(line)
    body = "\n\n".join(reversed(lines)) or "(no visible messages)"
    attributes = json.dumps({"title": title}, ensure_ascii=False)
    return f"\n<{CONTEXT_TAG}>{attributes}\n{body}\n</{CONTEXT_TAG}>\n"
