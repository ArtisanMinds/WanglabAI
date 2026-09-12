"""Remove conversations with confirmed missing uploads or expired generated images."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

import requests
from fastapi import HTTPException

from open_webui.config import CACHE_DIR
from open_webui.internal.db import get_db
from open_webui.models.agents import ACTIVE_RUN_STATUSES, AgentRun
from open_webui.models.chats import Chat, ChatFile, Chats
from open_webui.models.cleanup import remove_unreferenced_files
from open_webui.models.files import File
from open_webui.routers.dsh_history import _all_messages, _message_images, _referenced_files
from open_webui.storage.provider import LocalStorageProvider, Storage


def _file_exists(path: str | None) -> bool | None:
    if not path:
        return None
    try:
        Path(path).stat()
        return Path(path).is_file()
    except FileNotFoundError:
        return False
    except OSError:
        return None


def _expired_image(url: str) -> bool:
    """Only a confirmed 404/410 permits deletion; network/auth failures do not."""
    try:
        with requests.head(url, timeout=(3, 6), allow_redirects=False) as response:
            if response.status_code not in {404, 410}:
                return False
        with requests.get(url, timeout=(3, 6), allow_redirects=False, stream=True) as response:
            return response.status_code in {404, 410}
    except requests.RequestException:
        return False


def audit_chat_files(db, *, apply=False, external_hosts=(), external_domains=(), progress=None) -> dict:
    if not isinstance(Storage, LocalStorageProvider):
        raise ValueError("This audit requires local file storage")
    records = {row.id: row for row in db.query(File.id, File.path, File.meta)}
    availability = {file_id: _file_exists(row.path) for file_id, row in records.items()}
    links = defaultdict(set)
    for row in db.query(ChatFile.chat_id, ChatFile.file_id):
        links[row.chat_id].add(row.file_id)
    for row in records.values():
        chat_id = ((row.meta or {}).get("data") or {}).get("chat_id")
        if chat_id:
            links[chat_id].add(row.id)
    external = defaultdict(set)
    missing = defaultdict(set)
    stamps = {}
    inspected = 0
    hosts = {host.casefold() for host in external_hosts}
    domains = {domain.casefold().strip(".") for domain in external_domains if domain.strip(".")}
    cache_root = Path(CACHE_DIR).resolve()
    for chat in db.query(Chat.id, Chat.chat, Chat.updated_at).yield_per(8):
        inspected += 1
        stamps[chat.id] = chat.updated_at
        try:
            messages = _all_messages(chat.chat or {})
            references = set(_referenced_files(messages)) | links[chat.id]
            for file_id in references:
                if file_id not in availability or availability[file_id] is False:
                    missing[chat.id].add(f"file:{file_id}")
            for message in messages:
                for url, _ in _message_images(message):
                    if url.startswith("data:"):
                        continue
                    parts = urlsplit(url)
                    hostname = (parts.hostname or "").casefold().rstrip(".")
                    allowed = hostname in hosts or any(hostname == domain or hostname.endswith(f".{domain}") for domain in domains)
                    if parts.scheme in {"http", "https"} and allowed:
                        external[url].add(chat.id)
                    elif not parts.netloc and parts.path.startswith("/cache/image/"):
                        path = (cache_root / unquote(parts.path.removeprefix("/cache/"))).resolve()
                        if path.is_relative_to(cache_root) and _file_exists(str(path)) is False:
                            missing[chat.id].add(f"cache:{path}")
        except (TypeError, ValueError, HTTPException):
            # Unsupported legacy message formats are retained for manual review.
            continue
        if progress and inspected % 1000 == 0:
            progress({"chats_scanned": inspected, "missing_candidates": len(missing)})
    if progress:
        progress({"chats_scanned": inspected, "external_images": len(external)})
    expired = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        checks = {pool.submit(_expired_image, url): url for url in external}
        for index, result in enumerate(as_completed(checks), 1):
            if result.result():
                expired += 1
                url = checks[result]
                for chat_id in external[url]:
                    missing[chat_id].add(f"expired:{url}")
            if progress and index % 100 == 0:
                progress({"external_checked": index, "external_expired": expired})

    removed = 0
    if apply:
        ids = sorted(missing)
        for offset in range(0, len(ids), 100):
            batch = ids[offset:offset + 100]
            active = {row.chat_id for row in db.query(AgentRun.chat_id).filter(
                AgentRun.chat_id.in_(batch), AgentRun.status.in_(ACTIVE_RUN_STATUSES),
            )}
            current = db.query(Chat.id, Chat.updated_at).filter(Chat.id.in_(batch)).with_for_update().all()
            stable = [row.id for row in current if row.id not in active and row.updated_at == stamps[row.id]]
            if stable:
                Chats._delete_chat_rows(db, stable)
                removed += len(stable)
            else:
                db.rollback()
        unlinked_missing = [file_id for file_id, exists in availability.items() if exists is False]
        for offset in range(0, len(unlinked_missing), 500):
            remove_unreferenced_files(db, file_ids=unlinked_missing[offset:offset + 500])
        db.commit()
    return {
        "applied": apply, "chats_scanned": inspected,
        "missing_local_files": sum(exists is False for exists in availability.values()),
        "external_images_checked": len(external), "expired_external_images": expired,
        "affected_chats": len(missing), "chats_removed": removed,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--external-host", action="append", default=[])
    parser.add_argument("--external-domain", action="append", default=[])
    args = parser.parse_args()
    with get_db() as db:
        result = audit_chat_files(db, apply=args.apply, external_hosts=args.external_host, external_domains=args.external_domain,
                                 progress=lambda value: print(json.dumps(value), flush=True))
        print(json.dumps(result), flush=True)
