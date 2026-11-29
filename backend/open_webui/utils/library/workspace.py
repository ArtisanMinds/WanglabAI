"""Library organization uses the ordinary, user-owned workspace folder tree."""

import asyncio
import json
import logging
import time
import uuid
from pathlib import PurePosixPath

import httpx
from fastapi import HTTPException, Request
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import load_only

from open_webui.internal.db import get_db
from open_webui.models.folders import Folder, folder_workspace_bindings
from open_webui.models.library import LibraryPaper, LibrarySetting

log = logging.getLogger(__name__)


def library_folder_id(user_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"wanglab:library-folder:{user_id}"))


def is_library_folder(folder) -> bool:
    return (folder.id == library_folder_id(str(folder.user_id))
            and (folder.meta or {}).get("system") == "library")


def library_enabled(user_id: str, db=None) -> bool:
    if db is None:
        with get_db() as session:
            return library_enabled(user_id, session)
    row = db.get(LibrarySetting, user_id)
    return not row or (row.data or {}).get("enabled", True) is not False


def ensure_library_folder(db, user_id: str):
    identity = library_folder_id(user_id)
    folder = db.get(Folder, identity)
    if folder is not None:
        if folder.user_id != user_id or not is_library_folder(folder):
            raise HTTPException(409, "Library folder identity conflicts with an existing folder")
        return folder
    now = int(time.time())
    folder = Folder(id=identity, user_id=user_id, name="Library", parent_id=None,
                    meta={"system": "library"}, data={}, items={}, is_expanded=False,
                    created_at=now, updated_at=now)
    binding = folder_workspace_bindings([folder])[identity]
    folder.meta = {**folder.meta, **binding.metadata()}
    try:
        with db.begin_nested():
            db.add(folder)
            db.flush()
    except IntegrityError:
        folder = db.get(Folder, identity)
        if folder is None or folder.user_id != user_id or not is_library_folder(folder):
            raise HTTPException(409, "Library folder could not be created")
    return folder


def library_tree(db, user_id: str):
    root = ensure_library_folder(db, user_id)
    owned = db.query(Folder).filter_by(user_id=user_id).all()
    by_id = {folder.id: folder for folder in owned}
    included = {root.id}
    while True:
        children = {folder.id for folder in owned if folder.parent_id in included}
        if children <= included:
            break
        included.update(children)
    return root, by_id, included, folder_workspace_bindings(owned)


def require_library_folder(db, user_id: str, folder_id: str):
    _, by_id, included, _ = library_tree(db, user_id)
    if folder_id not in included:
        raise HTTPException(404, "Library folder not found")
    return by_id[folder_id]


def folder_dict(folder, binding, *, count=0, direct_count=0):
    return {"id": folder.id, "parent_id": None if is_library_folder(folder) else folder.parent_id,
            "name": folder.name, "is_default": is_library_folder(folder),
            "workspace_root": binding.root, "paper_count": count, "direct_paper_count": direct_count}


def list_folders(db, user_id: str):
    from open_webui.utils.library.service import personal_papers

    if not library_enabled(user_id, db):
        return {"root_id": library_folder_id(user_id), "items": []}
    root, by_id, included, bindings = library_tree(db, user_id)
    for paper in db.query(LibraryPaper).options(load_only(LibraryPaper.id, LibraryPaper.folder_id, LibraryPaper.metadata_json)).filter_by(
            user_id=user_id, folder_id=None):
        if not (paper.metadata_json or {}).get("workspace"):
            paper.folder_id = root.id
    counts = dict(db.query(LibraryPaper.folder_id, func.count(LibraryPaper.id)).filter_by(
        user_id=user_id, deleted_at=None).filter(
        *personal_papers(),
    ).group_by(LibraryPaper.folder_id).all())
    subtree_counts = {identity: 0 for identity in included}
    for identity in included:
        count, current, visited = counts.get(identity, 0), identity, set()
        while current in included and current not in visited:
            visited.add(current)
            subtree_counts[current] += count
            current = by_id[current].parent_id
    return {"root_id": root.id, "items": [folder_dict(by_id[identity], bindings[identity], count=subtree_counts[identity], direct_count=counts.get(identity, 0))
        for identity in sorted(included, key=lambda identity: (identity != root.id, by_id[identity].name.casefold(), identity))]}


def validate_folder_name(value: str) -> str:
    name = value.strip()
    if not name or len(name) > 200 or name in {".", ".."} or any(char in name for char in "/\\\x00"):
        raise HTTPException(422, "Choose a valid folder name")
    return name


def workspace_scope(user_id: str, folder, bindings):
    from open_webui.routers.agent_files import WorkspaceScope
    binding = bindings[folder.id]
    return WorkspaceScope(user_id, binding.project_id, None, binding.root, folder.id)


def _folder_scope(user_id: str, folder_id: str):
    with get_db() as db:
        _, by_id, included, bindings = library_tree(db, user_id)
        if folder_id not in included:
            raise HTTPException(404, "Library folder not found")
        scope = workspace_scope(user_id, by_id[folder_id], bindings)
        db.commit()
    return scope


async def prepare_folder(request: Request, user, folder_id: str):
    from open_webui.routers.agent_files import ensure_shared_folder_workspace
    scope = await asyncio.to_thread(_folder_scope, str(user.id), folder_id)
    await ensure_shared_folder_workspace(request, user, scope)
    return scope


async def create_folder(request: Request, user, name: str, parent_id: str | None):
    from open_webui.routers.agent_files import ensure_shared_folder_workspace
    name = validate_folder_name(name)
    with get_db() as db:
        root, by_id, included, _ = library_tree(db, str(user.id))
        parent_id = parent_id or root.id
        if parent_id not in included:
            raise HTTPException(404, "Library folder not found")
        if any(folder.parent_id == parent_id and folder.name.casefold() == name.casefold() for folder in by_id.values()):
            raise HTTPException(409, "A folder with this name already exists")
        now = int(time.time())
        folder = Folder(id=str(uuid.uuid4()), user_id=str(user.id), parent_id=parent_id,
            name=name, meta={}, data={}, items={}, is_expanded=False, created_at=now, updated_at=now)
        bindings = folder_workspace_bindings([*by_id.values(), folder])
        binding = bindings[folder.id]
        if any(item.root == binding.root for identity, item in bindings.items() if identity != folder.id):
            raise HTTPException(409, "A folder already uses this workspace directory")
        folder.meta = binding.metadata()
        await ensure_shared_folder_workspace(request, user, workspace_scope(str(user.id), folder, bindings))
        db.add(folder)
        db.commit()
        return folder_dict(folder, binding)


async def update_folder(request: Request, user, folder_id: str, changes: dict):
    from open_webui.routers import agent_files
    with get_db() as db:
        root, by_id, included, bindings = library_tree(db, str(user.id))
        if folder_id not in included:
            raise HTTPException(404, "Library folder not found")
        folder = by_id[folder_id]
        name = validate_folder_name(changes.get("name", folder.name))
        parent_id = changes.get("parent_id", folder.parent_id)
        if folder.id == root.id:
            # Like ordinary folders, renaming the root keeps its pinned directory.
            if parent_id != folder.parent_id:
                raise HTTPException(422, "Move the Library root from the workspace folder menu")
            folder.name, folder.updated_at = name, int(time.time())
            folder.meta = {**(folder.meta or {}), "workspace_label": name}
            db.commit()
            return folder_dict(folder, bindings[folder.id])
        parent_id = parent_id or root.id
        if parent_id not in included:
            raise HTTPException(404, "Library folder not found")
        ancestor_id, seen = parent_id, {folder.id}
        while ancestor_id is not None:
            if ancestor_id in seen:
                raise HTTPException(422, "A folder cannot contain itself")
            seen.add(ancestor_id)
            ancestor_id = by_id[ancestor_id].parent_id if ancestor_id in by_id else None
        if any(item.id != folder_id and item.parent_id == parent_id and item.name.casefold() == name.casefold()
               for item in by_id.values()):
            raise HTTPException(409, "A folder with this name already exists")
        source = bindings[folder_id].root
        target = bindings[parent_id].root + "/" + name
        scope = workspace_scope(str(user.id), by_id[parent_id], bindings)
        db.commit()
    if source != target:
        await agent_files.ensure_shared_folder_workspace(request, user, scope)
        moved = agent_files._request_with(request, method="POST", body=json.dumps({
            "source": source, "destination": target}).encode())
        result, _ = await agent_files._proxy_json(moved, user, "files/move")
        if result.get("source") != source or result.get("destination") != target:
            raise HTTPException(502, "Invalid workspace move response")
        await asyncio.to_thread(agent_files.move_file_locations, str(user.id),
            str(PurePosixPath(source).parent), PurePosixPath(source).name, scope.root, name)
    with get_db() as db:
        folder = db.query(Folder).filter_by(id=folder_id, user_id=str(user.id)).one()
        folder.name, folder.parent_id, folder.updated_at = name, parent_id, int(time.time())
        folder.meta = {**(folder.meta or {}), "workspace_root": target, "workspace_label": name,
                       "workspace_project_id": scope.project_id}
        db.commit()
        binding = folder_workspace_bindings([folder])[folder.id]
        return folder_dict(folder, binding)


async def delete_folder(request: Request, user, folder_id: str):
    """Delete a folder; its papers, subfolders, conversations and files move to the parent folder."""
    from open_webui.routers import agent_files
    from open_webui.models.chats import Chat
    with get_db() as db:
        _, by_id, included, bindings = library_tree(db, str(user.id))
        if folder_id not in included:
            raise HTTPException(404, "Library folder not found")
        if is_library_folder(by_id[folder_id]):
            raise HTTPException(409, "The Library root cannot be deleted")
        parent_id = by_id[folder_id].parent_id
        children = [folder.id for folder in by_id.values() if folder.parent_id == folder_id]
        papers = [row.id for row in db.query(LibraryPaper.id).filter_by(user_id=str(user.id), folder_id=folder_id, deleted_at=None)]
        chats = [row.id for row in db.query(Chat.id).filter_by(user_id=str(user.id), folder_id=folder_id)]
    for child in children:
        await update_folder(request, user, child, {"parent_id": parent_id})
    for paper_id in papers:
        await move_paper(request, user, paper_id, parent_id)
    for chat_id in chats:
        await move_chat(request, user, chat_id, parent_id)
    with get_db() as db:
        _, by_id, included, bindings = library_tree(db, str(user.id))
        scope = workspace_scope(str(user.id), by_id[folder_id], bindings)
    listing = await agent_files._list(request, user, ".", scope)
    for entry in listing.get("entries", []):
        # Files someone placed in the folder directory follow its papers to the parent.
        if not entry.get("name"):
            continue
        move = agent_files._request_with(request, method="POST", body=json.dumps({
            "folder_id": folder_id, "source": entry["name"], "destination": entry["name"],
            "destination_scope": {"folder_id": parent_id}}).encode())
        await agent_files.move_workspace_entry(move, user)
    with get_db() as db:
        folder = db.query(Folder).filter_by(id=folder_id, user_id=str(user.id)).first()
        if (db.query(Folder.id).filter_by(user_id=str(user.id), parent_id=folder_id).first()
                or db.query(LibraryPaper.id).filter_by(user_id=str(user.id), folder_id=folder_id, deleted_at=None).first()
                or db.query(Chat.id).filter_by(user_id=str(user.id), folder_id=folder_id).first()):
            raise HTTPException(409, "Move the contents out before deleting this folder")
        if folder is not None:
            db.delete(folder)
            db.commit()
    # Ordinary folder deletion also leaves an empty directory to existing orphan cleanup.
    return {"deleted": True, "parent_id": parent_id}


async def move_chat(request: Request, user, chat_id: str, folder_id: str):
    """Move one conversation through the ordinary chat folder move (files and working directory included)."""
    from open_webui.routers import chats
    with get_db() as db:
        try:
            await chats.update_chat_folder_id_by_id(chat_id, chats.ChatFolderIdForm(folder_id=folder_id), request, user, db)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            # A conversation that is still replying stays where it is; the paper still moves.
            log.info("Library conversation %s not moved while replying", chat_id)


async def move_linked_conversation(request: Request, user, paper_id: str, folder_id: str):
    """The paper's Q&A conversations follow the paper, except those the reader filed outside the Library."""
    from open_webui.models.chats import Chat

    user_id = str(user.id)
    linked_paper = Chat.meta["library"]["paper_id"].as_string()
    with get_db() as db:
        legacy_chat = db.query(LibraryPaper.metadata_json["library_chat_id"].as_string()).filter_by(
            id=paper_id, user_id=user_id, deleted_at=None,
        ).scalar_subquery()
        chats = db.query(Chat.id, Chat.folder_id).filter(
            Chat.user_id == user_id,
            or_(linked_paper == paper_id, and_(linked_paper.is_(None), Chat.id == legacy_chat)),
        ).all()
        _, _, included, _ = library_tree(db, user_id)
    for chat in chats:
        if chat.folder_id != folder_id and chat.folder_id in included:
            await move_chat(request, user, chat.id, folder_id)


async def publish_pdf(request: Request, user, paper_id: str):
    """Copy a retained original through the existing streamed workspace writer."""
    from open_webui.routers import agent_files
    from open_webui.utils.library import service, storage
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        document = service.require_document(db, paper)
        if (paper.metadata_json or {}).get("workspace"):
            return service.paper_dict(paper, document)
        root, by_id, included, bindings = library_tree(db, str(user.id))
        folder_id = paper.folder_id or root.id
        if folder_id not in included:
            raise HTTPException(404, "Library folder not found")
        scope = workspace_scope(str(user.id), by_id[folder_id], bindings)
        await agent_files.ensure_shared_folder_workspace(request, user, scope)
        listing = await agent_files._list(request, user, ".", scope)
        names = {entry.get("name") for entry in listing.get("entries", [])}
        name = document.filename
        if name in names:
            name = f"{PurePosixPath(name).stem} ({paper.id[:8]}).pdf"
        if name in names:
            raise HTTPException(409, "A file with this name already exists")
        with storage.get_document_path(document).open("rb") as original:
            multipart = httpx.Request("POST", "http://workspace/upload", files={"file": (name, original, "application/pdf")})
            chunks = iter(multipart.stream)
            async def receive():
                chunk = await asyncio.to_thread(next, chunks, None)
                return {"type": "http.request", "body": chunk or b"", "more_body": chunk is not None}
            upload = agent_files._request_with(request, method="POST", headers=dict(multipart.headers))
            # Match the established upload entry point, even if the source was a PATCH retry.
            upload.scope["path"] = "/api/v1/agent/files/upload"
            result = await agent_files.upload_to_workspace(Request(upload.scope, receive=receive), user, ".", scope)
        paper.folder_id = folder_id
        paper.metadata_json = {**(paper.metadata_json or {}), "workspace": {
            "folder_id": folder_id, "root": scope.root, "path": result["path"], "sha256": document.sha256}}
        paper.updated_at = int(time.time())
        db.commit()
        return service.paper_dict(paper, document)


def existing_pdf_location(db, user_id: str, path: str):
    _, _, included, bindings = library_tree(db, user_id)
    absolute = PurePosixPath(path)
    candidates = sorted(((identity, bindings[identity]) for identity in included),
                        key=lambda pair: len(pair[1].root), reverse=True)
    return next(({"folder_id": identity, "root": binding.root,
                  "path": str(absolute.relative_to(binding.root))}
                 for identity, binding in candidates
                 if absolute.is_relative_to(binding.root) and str(absolute) != binding.root), None)


def bind_existing_pdf(user_id: str, paper_id: str, path: str) -> None:
    """An import already inside Library keeps that file, rather than adding a copy beside it."""
    from open_webui.utils.library import service
    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id, lock=True)
        if (paper.metadata_json or {}).get("workspace"):
            return
        location = existing_pdf_location(db, user_id, path)
        if location is None:
            return
        document = service.require_document(db, paper)
        paper.folder_id = location["folder_id"]
        paper.metadata_json = {**(paper.metadata_json or {}), "workspace": {
            **location, "sha256": document.sha256}}
        paper.updated_at = int(time.time())
        db.commit()


async def move_paper(request: Request, user, paper_id: str, folder_id: str):
    from open_webui.routers import agent_files
    from open_webui.utils.library import service
    with get_db() as db:
        require_library_folder(db, str(user.id), folder_id)
    await publish_pdf(request, user, paper_id)
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        target = require_library_folder(db, str(user.id), folder_id)
        if paper.folder_id == target.id:
            return
        location = dict((paper.metadata_json or {})["workspace"])
        name = PurePosixPath(location["path"]).name
        db.commit()
    move = agent_files._request_with(request, method="POST", body=json.dumps({
        "folder_id": location["folder_id"], "source": location["path"], "destination": name,
        "destination_scope": {"folder_id": folder_id}}).encode())
    await agent_files.move_workspace_entry(move, user)
    await move_linked_conversation(request, user, paper_id, folder_id)


def relocate_papers(db, user_id: str, source: str, destination: str):
    """Called by the ordinary file move transaction, preserving paper identities."""
    old, new = PurePosixPath(source), PurePosixPath(destination)
    folders = db.query(Folder).filter_by(user_id=user_id).all()
    bindings = folder_workspace_bindings(folders)
    candidates = sorted(bindings.items(), key=lambda pair: len(pair[1].root), reverse=True)
    for paper in db.query(LibraryPaper).filter_by(user_id=user_id).with_for_update().all():
        metadata = dict(paper.metadata_json or {})
        location = metadata.get("workspace") or {}
        if not location.get("root") or not location.get("path"):
            continue
        path = PurePosixPath(location["root"], location["path"])
        if not path.is_relative_to(old):
            continue
        moved = new / path.relative_to(old)
        containing = next(((identity, binding) for identity, binding in candidates
                           if moved.is_relative_to(binding.root)), None)
        if containing:
            identity, binding = containing
            paper.folder_id = identity
            location = {**location, "folder_id": identity, "root": binding.root,
                        "path": str(moved.relative_to(binding.root))}
        else:
            paper.folder_id = None
            location = {**location, "folder_id": None, "root": str(moved.parent), "path": moved.name}
        paper.metadata_json = {**metadata, "workspace": location}
        paper.updated_at = int(time.time())
