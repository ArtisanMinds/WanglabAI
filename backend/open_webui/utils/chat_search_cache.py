"""Short-lived native search snapshots shared by WebUI processes during paging."""

import asyncio
import hashlib
import json
import logging
import time
import uuid
from collections import OrderedDict


log = logging.getLogger(__name__)
_TTL = 120
_MAX_BYTES = 16 * 1024 * 1024
_local: OrderedDict[str, tuple[float, str]] = OrderedDict()


def _key(user_id: str, search_id: str) -> str:
    owner = hashlib.sha256(user_id.encode()).hexdigest()
    return f"wanglabai:chat-search:v2:{owner}:{search_id}"


async def load_search_snapshot(redis, user_id: str, search_id: str, query: str):
    key = _key(user_id, search_id)
    raw = None
    if redis is not None:
        try:
            raw = await asyncio.wait_for(redis.get(key), timeout=0.2)
        except Exception:
            log.debug("Search snapshot cache unavailable", exc_info=True)
    if raw is None:
        expires, raw = _local.get(key, (0, None))
        if expires <= time.monotonic():
            _local.pop(key, None)
            return None
    try:
        value = json.loads(raw)
        return value if value.get("query") == query else None
    except (ValueError, TypeError, AttributeError):
        return None


async def save_search_snapshot(redis, user_id: str, query: str, value: dict) -> str | None:
    raw = json.dumps({**value, "query": query}, ensure_ascii=True, separators=(",", ":"))
    if len(raw) > _MAX_BYTES:
        return None
    search_id = uuid.uuid4().hex
    key = _key(user_id, search_id)
    now = time.monotonic()
    for old_key, (expires, _) in list(_local.items()):
        if expires <= now:
            _local.pop(old_key)
    size = sum(len(item[1]) for item in _local.values())
    while _local and (size + len(raw) > _MAX_BYTES or len(_local) >= 64):
        _, (_, removed) = _local.popitem(last=False)
        size -= len(removed)
    _local[key] = (now + _TTL, raw)
    if redis is not None:
        try:
            await asyncio.wait_for(redis.set(key, raw, ex=_TTL), timeout=0.2)
        except Exception:
            log.debug("Search snapshot cache unavailable", exc_info=True)
    return search_id
