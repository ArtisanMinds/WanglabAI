"""Live editing of group writing sources. Production uses one ASGI worker."""

import asyncio
import json
import logging
from bisect import bisect_right
from collections import Counter, OrderedDict, deque
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pycrdt as Y
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from open_webui.models.library_writing import WritingFile, WritingProject
from open_webui.routers import library_writing as writing
from open_webui.models.users import User
from open_webui.utils.auth import VERIFIED_USER_ROLES, get_verified_user_by_token
from open_webui.utils.library import writing_proofreading

router = APIRouter(prefix="/tex/projects")
log = logging.getLogger(__name__)


@dataclass
class Room:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    peers: dict = field(default_factory=dict)
    epoch: str = field(default_factory=lambda: uuid4().hex)
    doc: Y.Doc | None = None
    saved: dict = field(default_factory=dict)
    dirty: bool = False
    contributors: set[str] = field(default_factory=set)
    # Saved text plus unsaved edits as (bytes, inserted_by, deleted_by) runs, so history can colour lines by writer.
    authorship: list = field(default_factory=list)
    references: int = 0
    expired: bool = False


rooms: dict[tuple[str, str], Room] = {}
idle_rooms: OrderedDict[tuple[str, str], asyncio.TimerHandle] = OrderedDict()
ROOM_IDLE_SECONDS = 300
IDLE_ROOM_LIMIT = 32


def _evict_idle(key, room):
    idle_rooms.pop(key, None)
    if not room.references and rooms.get(key) is room:
        del rooms[key]


def _keep_idle(key, room):
    if room.doc is None or room.expired or room.dirty:
        del rooms[key]
        return
    idle_rooms[key] = asyncio.get_running_loop().call_later(ROOM_IDLE_SECONDS, _evict_idle, key, room)
    if len(idle_rooms) > IDLE_ROOM_LIMIT:
        oldest, timer = idle_rooms.popitem(last=False)
        timer.cancel()
        del rooms[oldest]


@dataclass
class PresenceRoom:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    peers: dict = field(default_factory=dict)
    references: int = 0
    next_member_color: int = 1


presence_rooms: dict[str, PresenceRoom] = {}
PRESENCE_ACCESS_INTERVAL = 5
PRESENCE_MEMBER_COLORS = 13


def _open(user_id, project_id, path):
    with writing.get_db() as db:
        project = writing._project(db, user_id, project_id)
        row = db.get(WritingFile, (project_id, path))
        if not writing._can_edit(db, project, user_id) or not (project.group_id or writing._member_ids(db, project)) or not row or row.revision <= 0:
            raise HTTPException(404, "Writing source not found")
        return {**writing._source_payload(db, path, row.revision, row.blob_hash),
                "size_bytes": project.size_bytes, "updated_at": project.updated_at}


def _access(project_id, path, users):
    # Fetch the revision and current participants without reading any source blobs.
    with writing.get_db() as db:
        project = db.get(WritingProject, project_id)
        row = db.get(WritingFile, (project_id, path))
        if not project or project.deleted_at is not None or not row or not (project.group_id or writing._member_ids(db, project)):
            return None, set()
        if project.group_id and project.owner_id in users:
            try:
                writing.groups.require_member(db, project.owner_id, project.group_id)
            except HTTPException:
                users = set(users) - {project.owner_id}
        verified = db.query(User.id).filter(User.id.in_(users), User.role.in_(VERIFIED_USER_ROLES))
        return row.revision, {uid for uid, in verified if writing._can_edit(db, project, uid)}


async def _close(ws, code):
    with suppress(RuntimeError, OSError, WebSocketDisconnect):
        await ws.close(code)


async def _authenticated(ws):
    try:
        credentials = await asyncio.wait_for(ws.receive_json(), timeout=10)
        token = credentials.get("token") if isinstance(credentials, dict) else None
        if isinstance(token, str):
            return await get_verified_user_by_token(token, getattr(ws.app.state, "redis", None))
    except (asyncio.TimeoutError, ValueError, WebSocketDisconnect, HTTPException):
        return None


async def _broadcast(room, data, *, exclude=None):
    async def deliver(peer):
        try:
            payload = data(peer) if callable(data) else data
            if payload is None:
                return
            send = peer.send_bytes if isinstance(payload, bytes) else peer.send_json
            await asyncio.wait_for(send(payload), timeout=3)
        except (RuntimeError, OSError, WebSocketDisconnect, asyncio.TimeoutError):
            room.peers.pop(peer, None)
            await _close(peer, 1013)

    await asyncio.gather(*(deliver(peer) for peer in tuple(room.peers) if peer is not exclude))


async def _expire(room, code):
    room.expired = True
    await asyncio.gather(*(_close(peer, code) for peer in tuple(room.peers)))
    room.peers.clear()


async def _persist(room, ws, user, project_id, path, request_id=None):
    if room.dirty and str(room.doc["source"]) == room.saved["content"]:
        room.dirty = False
        room.contributors.clear()
        room.authorship = [(room.saved["content"].encode(), None, None)]
    if room.dirty:
        source = writing.SaveFile(path=path, revision=room.saved["revision"], content=str(room.doc["source"]))
        context = {"line_authors": _line_authors(room.authorship)} if len(room.contributors) > 1 else None
        room.saved = await run_in_threadpool(writing.save_source_content, ws, project_id, source, False, user,
                                             participants=room.contributors, context=context)
        room.dirty = False
        room.contributors.clear()
        room.authorship = [(room.saved["content"].encode(), None, None)]
        await _broadcast(room, {**room.saved, "type": "saved", "requestId": request_id})
        if path.lower().endswith(".tex"):
            await _publish_room_proofreading(room, project_id, path, room.saved["revision"])
    elif request_id:
        await ws.send_json({**room.saved, "type": "saved", "requestId": request_id})


async def _validate_peers(room, project_id, path):
    revision, allowed = await run_in_threadpool(_access, project_id, path, set(room.peers.values()))
    for peer, uid in tuple(room.peers.items()):
        if uid not in allowed:
            room.peers.pop(peer)
            await _close(peer, 4403)
    if room.peers and revision != room.saved["revision"]:
        await _expire(room, 4409)


def _spelling_word(item):
    return item.get("matched_text", "").strip().casefold() if item.get("kind") == "Spelling" else None


def _proofreading_event(path, revision, items, words):
    filtered = None if items is None else [item for item in items if _spelling_word(item) not in words]
    return {"type": "proofreading", "path": path, "revision": revision, "items": filtered}


async def proofreading_event(project_id, path, revision, user_id):
    items = writing_proofreading.read(project_id, path, revision)
    words = await run_in_threadpool(writing.proofreading_words, project_id, {user_id}) if any(
        _spelling_word(item) for item in items or []) else {}
    return _proofreading_event(path, revision, items, words.get(user_id, ()))


async def _publish_room_proofreading(room, project_id, path, revision, *, user_id=None):
    items = writing_proofreading.read(project_id, path, revision)
    users = set(room.peers.values()) if user_id is None else {user_id} & set(room.peers.values())
    if not users:
        return
    words = await run_in_threadpool(writing.proofreading_words, project_id, users) if any(
        _spelling_word(item) for item in items or []) else {}
    messages = {uid: _proofreading_event(path, revision, items, words.get(uid, ())) for uid in users}
    await _broadcast(room, lambda peer: messages.get(room.peers.get(peer)))


async def publish_dictionary_word(scope, scope_id, word):
    open_projects = {project for project, _ in rooms}
    projects = ({scope_id} if scope == "project" else
                await run_in_threadpool(writing.dictionary_group_projects, scope_id, open_projects)
                if scope == "group" else open_projects)
    changed = []
    for (project, path), room in tuple(rooms.items()):
        if project not in projects or not room.saved or not room.peers:
            continue
        revision = room.saved["revision"]
        items = writing_proofreading.read(project, path, revision)
        if any(_spelling_word(item) == word.casefold() for item in items or []):
            changed.append(publish_proofreading(project, path, revision, user_id=scope_id if scope == "personal" else None))
    await asyncio.gather(*changed)


async def publish_proofreading(project_id, path, revision, *, user_id=None):
    room = rooms.get((project_id, path))
    if room is not None:
        async with room.lock:
            await _validate_peers(room, project_id, path)
            if room.peers and room.saved["revision"] == revision:
                await _publish_room_proofreading(room, project_id, path, revision, user_id=user_id)


async def revalidate_project(project_id):
    for (room_project, path), room in tuple(rooms.items()):
        if room_project == project_id and room.peers:
            async with room.lock:
                await _validate_peers(room, project_id, path)


async def _receive(room, ws, user, project_id, path, message):
    await _validate_peers(room, project_id, path)
    if ws not in room.peers:
        return
    update = message.get("bytes")
    if update is not None:
        limit = writing.MAX_WORKSPACE_EDIT_BYTES
        if len(update) > limit + 65536:
            raise HTTPException(413, "Writing update is too large")
        # Validate a near-limit edit before changing the room shared by other writers.
        if len(room.doc["source"]) + len(update) > limit:
            candidate = Y.Doc({"source": Y.Text()})
            candidate.apply_update(room.doc.get_update())
            candidate.apply_update(update)
            size = len(str(candidate["source"]).encode())
            if size > limit:
                raise writing._writing_limit("edit_bytes", limit, size, path)
        _edit(room, user, lambda: room.doc.apply_update(update))
        await _broadcast(room, update, exclude=ws)
        return
    command = json.loads(message.get("text") or "{}")
    if not isinstance(command, dict) or command.get("type") not in {"save", "correct"}:
        raise ValueError("Invalid writing command")
    request_id = command.get("requestId")
    if not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
        raise ValueError("Invalid save request")
    try:
        if command["type"] == "correct":
            await _correct(room, user, command)
        await _persist(room, ws, user, project_id, path, request_id)
    except HTTPException as exc:
        await ws.send_json({"type": "error", "status": exc.status_code, "detail": exc.detail, "requestId": request_id})
        if exc.status_code in (403, 404) or (exc.status_code == 409 and command["type"] == "save"):
            await _expire(room, 4400 + exc.status_code % 100)


def _edit(room, user, change):
    source = room.doc["source"]
    subscription = source.observe(lambda event: _contributed(room, user, event.delta) if event.delta else None)
    try:
        change()
    finally:
        source.unobserve(subscription)


def _contributed(room, user, delta):
    room.dirty = True
    room.contributors.add(str(user.id))
    room.authorship = _attribute(room.authorship, delta, str(user.id))


def _attribute(runs, delta, author):
    # Y.Text deltas count UTF-8 bytes; deleted runs stay as tombstones only when they were saved text.
    queue, result = deque(runs), []

    def push(data, inserted, deleted):
        if result and result[-1][1:] == (inserted, deleted):
            data = result.pop()[0] + data
        result.append((data, inserted, deleted))

    def take(size, delete):
        while size:
            data, inserted, deleted = queue.popleft()
            if deleted is not None:
                push(data, inserted, deleted)
                continue
            if len(data) > size:
                queue.appendleft((data[size:], inserted, None))
                data = data[:size]
            size -= len(data)
            if not delete:
                push(data, inserted, None)
            elif inserted is None:
                push(data, None, author)

    for op in delta:
        if "insert" in op:
            push(op["insert"].encode(), author, None)
        else:
            take(op.get("retain", 0) + op.get("delete", 0), "delete" in op)
    for run in queue:
        push(*run)
    return result


def _line_authors(runs):
    # Lines are numbered like the history diff (str.splitlines). A line also counts its leading line break and
    # edits on the opposite side at its position, so split, joined and partly rewritten lines keep their writer.
    sides = {}
    for side in ("before", "after"):
        text, spans = "", []
        for data, inserted, deleted in runs:
            present, author = (inserted is None, deleted) if side == "before" else (deleted is None, inserted)
            part = data.decode()
            if present:
                if author:
                    spans.append((len(text), len(text) + len(part), author))
                text += part
            else:
                spans.append((len(text), None, inserted or deleted, len(part)))
        starts, offset = [], 0
        for line in text.splitlines(keepends=True):
            starts.append(offset)
            offset += len(line)
        if not starts:
            sides[side] = []
            continue
        weights = {}
        for start, end, author, *size in spans:
            first = min(bisect_right(starts, start) - 1, len(starts) - 1)
            last = first if end is None else min(bisect_right(starts, end) - 1, len(starts) - 1)
            for index in range(first, last + 1):
                line_end = starts[index + 1] if index + 1 < len(starts) else len(text)
                overlap = size[0] if end is None else min(end, line_end) - max(start, starts[index] - 1)
                weights.setdefault(index + 1, Counter())[author] += max(overlap, 1)
        ranges = []
        for number in sorted(weights):
            author = weights[number].most_common(1)[0][0]
            if ranges and ranges[-1][1] == number - 1 and ranges[-1][2] == author:
                ranges[-1][1] = number
            else:
                ranges.append([number, number, author])
        sides[side] = ranges
    return sides


async def _correct(room, user, command):
    before, replacement = command.get("content"), command.get("replacement")
    start, end = command.get("start"), command.get("end")
    if not (isinstance(before, str) and isinstance(replacement, str)
            and type(start) is int and type(end) is int and 0 <= start <= end <= len(before)):
        raise ValueError("Invalid proofreading correction")
    corrected = before[:start] + replacement + before[end:]
    if len(corrected.encode()) > writing.MAX_WORKSPACE_EDIT_BYTES:
        raise HTTPException(413, "Writing update is too large")
    text = room.doc["source"]
    current = str(text)
    if current == corrected:
        return
    if current != before:
        raise HTTPException(409, "The source changed. Open the proofreading suggestion again.")
    state = room.doc.get_state()
    offset = len(before[:start].encode())

    def change():
        with room.doc.transaction():
            del text[offset:offset + len(before[start:end].encode())]
            if replacement:
                text.insert(offset, replacement)
    _edit(room, user, change)
    await _broadcast(room, room.doc.get_update(state))


async def _start_room(room, user_id, project_id, path):
    current = await run_in_threadpool(_open, user_id, project_id, path)
    room.doc = Y.Doc({"source": Y.Text(current["content"])})
    room.saved = current
    room.authorship = [(current["content"].encode(), None, None)]


@router.websocket("/{project_id}/collaboration")
async def collaborate(ws: WebSocket, project_id: str, path: str):
    await ws.accept()
    if len(path) > writing.PATH_LIMIT or not writing.relative_path(path) or Path(path).suffix.lower() not in writing.SOURCE_EXTENSIONS:
        await _close(ws, 4404)
        return
    user = await _authenticated(ws)
    if not user:
        await _close(ws, 4401)
        return

    key = (project_id, path)
    timer = idle_rooms.pop(key, None)
    if timer is not None:
        timer.cancel()
    room = rooms.get(key)
    if room is None or room.expired:
        rooms[key] = room = Room()
    room.references += 1
    try:
        async with room.lock:
            if room.doc is None:
                await _start_room(room, str(user.id), project_id, path)
            else:
                revision, allowed = await run_in_threadpool(_access, project_id, path, [str(user.id)])
                if str(user.id) not in allowed:
                    raise HTTPException(404, "Writing source not found")
                if timer is not None and revision != room.saved["revision"] and not room.expired:
                    room.epoch = uuid4().hex
                    await _start_room(room, str(user.id), project_id, path)
                elif room.expired or revision != room.saved["revision"]:
                    await _expire(room, 4409)
                    await _close(ws, 4409)
                    return
            await ws.send_json({**room.saved, "type": "ready", "epoch": room.epoch})
            await ws.send_bytes(room.doc.get_update())
            if path.lower().endswith(".tex"):
                await ws.send_json(await proofreading_event(project_id, path, room.saved["revision"], str(user.id)))
            room.peers[ws] = str(user.id)
        while ws in room.peers:
            try:
                message = await asyncio.wait_for(ws.receive(), timeout=PRESENCE_ACCESS_INTERVAL)
            except TimeoutError:
                async with room.lock:
                    await _validate_peers(room, project_id, path)
                continue
            if message["type"] == "websocket.disconnect":
                break
            async with room.lock:
                if ws in room.peers:
                    await _receive(room, ws, user, project_id, path, message)
    except HTTPException as exc:
        if ws in room.peers:
            await ws.send_json({"type": "error", "status": exc.status_code, "detail": exc.detail})
        await _close(ws, 4400 + exc.status_code % 100)
    except (ValueError, TypeError):
        await _close(ws, 4400)
    except (WebSocketDisconnect, OSError):
        pass
    finally:
        async with room.lock:
            try:
                if ws in room.peers and room.dirty and not room.expired:
                    await _validate_peers(room, project_id, path)
                    if room.peers.pop(ws, None) is not None:
                        await _persist(room, ws, user, project_id, path)
            except HTTPException as exc:
                if exc.status_code == 409:
                    await _expire(room, 4409)
                elif room.peers:
                    await _broadcast(room, {"type": "error", "status": exc.status_code, "detail": exc.detail})
                else:
                    log.warning("Writing disconnect save failed for %s (HTTP %s)", project_id, exc.status_code)
            finally:
                room.peers.pop(ws, None)
                room.references -= 1
                if not room.references and rooms.get(key) is room:
                    _keep_idle(key, room)


def _presence_identity(project_id, user_id):
    with writing.get_db() as db:
        project = writing._project(db, user_id, project_id)
        user = db.query(User.name).filter(User.id == user_id, User.role.in_(VERIFIED_USER_ROLES)).one_or_none()
        if user is None:
            raise HTTPException(404, "Writing project not found")
        return user.name, project.owner_id == user_id


def _presence_position(command):
    if not isinstance(command, dict) or command.get("type") != "position":
        raise ValueError("Invalid writing presence command")
    path = command.get("path")
    if path is None:
        return None
    line, column = command.get("line"), command.get("column")
    if (not isinstance(path, str) or len(path) > writing.PATH_LIMIT or not writing.relative_path(path)
            or Path(path).suffix.lower() not in writing.SOURCE_EXTENSIONS
            or type(line) is not int or not 1 <= line <= writing.MAX_WORKSPACE_EDIT_BYTES
            or type(column) is not int or not 0 <= column <= writing.MAX_WORKSPACE_EDIT_BYTES):
        raise ValueError("Invalid writing cursor")
    return {"path": path, "line": line, "column": column}


def _presence_source(project_id, path):
    with writing.get_db() as db:
        source = db.get(WritingFile, (project_id, path))
        return source is not None and source.revision > 0 and source.blob_hash is not None


async def _publish_presence(room):
    while room.peers:
        peers = {}
        for entry in room.peers.values():
            peers[entry["id"]] = entry
        count = len(room.peers)
        await _broadcast(room, {"type": "presence", "peers": list(peers.values())})
        if len(room.peers) == count:
            break


@router.websocket("/{project_id}/presence")
async def writing_presence(ws: WebSocket, project_id: str):
    await ws.accept()
    user = await _authenticated(ws)
    if not user:
        await _close(ws, 4401)
        return
    user_id = str(user.id)
    try:
        name, owner = await run_in_threadpool(_presence_identity, project_id, user_id)
    except HTTPException:
        await _close(ws, 4403)
        return
    room = presence_rooms.setdefault(project_id, PresenceRoom())
    room.references += 1
    try:
        async with room.lock:
            same_user = next((peer for peer in room.peers.values() if peer["id"] == user_id), None)
            if same_user is not None:
                color = same_user["color"]
            elif owner:
                color = 0
            else:
                color = room.next_member_color
                room.next_member_color = color % PRESENCE_MEMBER_COLORS + 1
            room.peers[ws] = {"id": user_id, "name": name, "color": color, "position": None}
            await _publish_presence(room)
        check_at = monotonic() + PRESENCE_ACCESS_INTERVAL
        while ws in room.peers:
            command = None
            try:
                command = await asyncio.wait_for(ws.receive_json(), timeout=max(0, check_at - monotonic()))
            except asyncio.TimeoutError:
                pass
            if monotonic() >= check_at:
                name, _ = await run_in_threadpool(_presence_identity, project_id, user_id)
                check_at = monotonic() + PRESENCE_ACCESS_INTERVAL
            if command is not None:
                position = _presence_position(command)
                previous = room.peers.get(ws, {}).get("position")
                if position and (not previous or previous["path"] != position["path"]):
                    if not await run_in_threadpool(_presence_source, project_id, position["path"]):
                        position = None
                async with room.lock:
                    if (entry := room.peers.pop(ws, None)) is None:
                        break
                    room.peers[ws] = {**entry, "name": name, "position": position}
                    await _publish_presence(room)
    except HTTPException:
        await _close(ws, 4403)
    except (ValueError, TypeError):
        await _close(ws, 4400)
    except (WebSocketDisconnect, OSError):
        pass
    finally:
        async with room.lock:
            if room.peers.pop(ws, None) is not None:
                await _publish_presence(room)
            room.references -= 1
            if not room.references:
                del presence_rooms[project_id]
