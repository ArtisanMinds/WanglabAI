"""Backfill historical attachment links before retiring orphaned file records."""

import argparse
from collections import defaultdict
import json
import time
import uuid

from open_webui.internal.db import get_db
from open_webui.models.chats import Chat, ChatFile
from open_webui.models.cleanup import remove_unreferenced_files
from open_webui.models.files import File
from open_webui.utils.chat_file_references import chat_file_references


def repair_chat_files(db, *, apply: bool = False, grace_seconds: int = 3600) -> dict:
    """Scan saved references once; never remove chats or unsubmitted drafts."""
    chats = {row.id: row for row in db.query(Chat.id, Chat.user_id, Chat.meta, Chat.share_id)}
    files = {row.id: row for row in db.query(File.id, File.user_id, File.meta, File.created_at)}
    existing = {(row.chat_id, row.file_id) for row in db.query(ChatFile.chat_id, ChatFile.file_id).join(Chat, Chat.id == ChatFile.chat_id)}
    links = defaultdict(dict)
    for chat_id, file_id in existing:
        links[chat_id][file_id] = None
    for file in files.values():
        data = (file.meta or {}).get("data") or {}
        if data.get("wangh_draft_attachment"):
            continue
        chat_id = data.get("chat_id")
        if chat_id in chats and chats[chat_id].user_id == file.user_id:
            links[chat_id][file.id] = data.get("message_id")
    scanned = 0
    # Streaming avoids retaining all historical message bodies in memory.
    for chat in db.query(Chat.id, Chat.chat).yield_per(16):
        scanned += 1
        for file_id, message_id in chat_file_references(chat.chat or {}).items():
            if file_id in files and files[file_id].user_id == chats[chat.id].user_id:
                links[chat.id][file_id] = message_id
    parents = {}
    unresolved_owners = set()
    for chat in chats.values():
        parent_id = (chat.meta or {}).get("fork_source_chat_id")
        if parent_id:
            if parent_id in chats and chats[parent_id].user_id == chat.user_id:
                parents[chat.id] = parent_id
            elif parent_id not in chats:
                unresolved_owners.add(chat.user_id)
        if chat.share_id in chats:
            parents[chat.share_id] = chat.id
    for _ in range(len(parents)):
        changed = False
        for child_id, parent_id in parents.items():
            for file_id, message_id in tuple(links[parent_id].items()):
                if file_id not in links[child_id]:
                    links[child_id][file_id] = message_id
                    changed = True
        if not changed:
            break
    retained = {file_id for references in links.values() for file_id in references}
    cutoff = int(time.time()) - grace_seconds
    orphans = []
    deferred = 0
    for file in files.values():
        if file.id in retained:
            continue
        data = (file.meta or {}).get("data") or {}
        if data.get("wangh_draft_attachment") or (file.created_at or 0) >= cutoff:
            continue
        # A native fork whose original chat was deleted may still read its
        # imported images. Retain that owner's uncertain files for native audit.
        if file.user_id in unresolved_owners:
            deferred += 1
            continue
        orphans.append(file.id)
    new_links = [(chat_id, file_id, message_id) for chat_id, references in links.items()
                 for file_id, message_id in references.items() if (chat_id, file_id) not in existing]
    removed = 0
    if apply:
        now = int(time.time())
        for offset in range(0, len(new_links), 500):
            db.add_all(ChatFile(
                id=str(uuid.uuid4()), chat_id=chat_id, user_id=chats[chat_id].user_id,
                file_id=file_id, message_id=message_id, created_at=now, updated_at=now,
            ) for chat_id, file_id, message_id in new_links[offset:offset + 500])
            db.flush()
        for offset in range(0, len(orphans), 500):
            removed += remove_unreferenced_files(db, file_ids=orphans[offset:offset + 500])
        db.commit()
    return {"applied": apply, "chats_scanned": scanned, "links_added": len(new_links),
            "orphan_candidates": len(orphans), "orphan_records_removed": removed,
            "files_retained_for_native_audit": deferred}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit links and enqueue orphan file cleanup during maintenance")
    args = parser.parse_args()
    with get_db() as session:
        print(json.dumps(repair_chat_files(session, apply=args.apply), sort_keys=True))
