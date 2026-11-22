"""Current proofreading results shared by the writing router and its collaboration rooms."""

import json
from collections import OrderedDict


MAX_CACHE_BYTES = 32 * 1024**2
MAX_CACHE_ENTRIES = 128
_results: OrderedDict[tuple[str, str, int], bytes] = OrderedDict()
_size = 0


def read(project_id, path, revision):
    key = (project_id, path, revision)
    payload = _results.get(key)
    if payload is None:
        return None
    _results.move_to_end(key)
    return json.loads(payload)


def store(project_id, path, revision, items):
    global _size
    key = (project_id, path, revision)
    payload = json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode()
    _size += len(payload) - len(_results.pop(key, b""))
    _results[key] = payload
    while _size > MAX_CACHE_BYTES or len(_results) > MAX_CACHE_ENTRIES:
        _, removed = _results.popitem(last=False)
        _size -= len(removed)
