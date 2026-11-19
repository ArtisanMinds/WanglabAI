import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Request
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.chats import _retain_composer_images
from open_webui.models.files import File
from open_webui.models.folders import Folder
from open_webui.models.storage import StorageObject
from open_webui.models.agents import AgentSession
from open_webui.models.chats import Chat, ChatFile, Chats
from open_webui.routers import agent_files
from open_webui.storage import provider


def test_inventory_separates_existing_bytes_missing_originals_and_cache(monkeypatch, tmp_path):
    original = tmp_path / "report.pdf"
    original.write_bytes(b"%PDF-original")
    cache = tmp_path / "draft.png"
    cache.write_bytes(b"image")
    rows = [
        SimpleNamespace(id="original", filename="report.pdf", path=str(original), meta={"size": 999999}, created_at=1, updated_at=2, text_available=True),
        SimpleNamespace(id="missing", filename="old.pdf", path=str(tmp_path / "old.pdf"), meta={"size": 2048}, created_at=1, updated_at=2, text_available=True),
        SimpleNamespace(id="cache", filename="draft.png", path=str(cache), meta={"size": 999999, "data": {"wangh_draft_attachment": True}}, created_at=1, updated_at=2, text_available=False),
    ]
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = rows
    db.query.return_value.outerjoin.return_value.filter.return_value.all.return_value = []
    monkeypatch.setattr(agent_files, "get_db", lambda: nullcontext(db))
    monkeypatch.setattr(provider, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(agent_files, "Storage", provider.LocalStorageProvider())

    visible, _ = agent_files._personal_file_sources("owner")
    assert [file["file_id"] for file in visible] == ["original", "missing"]
    assert visible[0]["size"] == 13
    assert visible[1]["content_available"] is False
    assert visible[1]["text_available"] is True
    inventory, _ = agent_files._personal_file_sources("owner", include_cache=True)
    assert agent_files._file_availability(inventory) == {
        "record_count": 2, "available_count": 1, "cached_count": 1, "cached_bytes": 5,
        "text_only_count": 1, "missing_count": 1, "missing_bytes": 2048, "stored_bytes": 18,
    }


def test_sent_images_are_retained_atomically_and_only_for_their_owner():
    engine = create_engine("sqlite:///:memory:")
    for model in (File, Chat, ChatFile):
        model.__table__.create(engine)
    with Session(engine) as db:
        for id, owner in [("own", "alice"), ("other", "bob")]:
            db.add(File(id=id, user_id=owner, filename="photo.png", path=f"/cache/{id}", meta={"data": {"wangh_draft_attachment": True}}))
        db.commit()
        chat = SimpleNamespace(id="image-chat", user_id="alice", chat={"history": {"messages": {
            "prompt": {"role": "user", "files": [{"id": "own", "staged": True}, {"id": "other", "staged": True}]},
        }}})
        _retain_composer_images(db, chat)
        db.rollback()
        assert db.get(File, "own").meta["data"]["wangh_draft_attachment"] is True
        _retain_composer_images(db, chat)
        db.commit()
        assert db.get(File, "own").meta["data"] == {"chat_id": "image-chat"}
        assert db.get(File, "own").path == "/cache/own"
        assert db.get(File, "other").meta["data"]["wangh_draft_attachment"] is True
    engine.dispose()


def test_file_chat_links_use_full_paths_and_current_owner(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    for model in (File, Chat, ChatFile, AgentSession):
        model.__table__.create(engine)
    root = "/home/user/workspace/.folders/project"
    scope = agent_files.WorkspaceScope("alice", None, None, root)
    with Session(engine) as db:
        for id, user_id in (("uploaded", "alice"), ("generated", "alice"), ("other", "bob")):
            db.add(Chat(id=id, user_id=user_id, title=id, chat={}, created_at=1, updated_at=2))
        db.add(File(id="staged", user_id="alice", filename="report.pdf", meta={"data": {
            "destinations": {f"uploaded:{root}": {"path": "src/report.pdf"}},
        }}))
        db.add(File(id="image", user_id="alice", filename="report.png", meta={
            "workspace": {"root": root, "path": "src/report.png"},
        }))
        for id, owner in (("generated", "alice"), ("other", "bob")):
            db.add(ChatFile(id=f"link-{id}", user_id=owner, chat_id=id,
                            file_id="image", created_at=1, updated_at=1))
        db.commit()
        monkeypatch.setattr(agent_files, "get_db", lambda: nullcontext(db))
        owner = SimpleNamespace(id="alice")
        assert agent_files._source_chats(owner, scope, "src/report.pdf", None, set()) == [
            {"id": "uploaded", "title": "uploaded", "created_at": 1, "updated_at": 2},
        ]
        assert agent_files._source_chats(owner, scope, "elsewhere/report.pdf", None, set()) == []
        assert agent_files._source_chats(owner, scope, "src/report.png", None, set()) == [
            {"id": "generated", "title": "generated", "created_at": 1, "updated_at": 2},
        ]
        assert agent_files._source_chats(owner, scope, "src/report.png", "image", set()) == [
            {"id": "generated", "title": "generated", "created_at": 1, "updated_at": 2},
        ]
    engine.dispose()


def test_reused_attachment_keeps_existing_link_and_adds_new_files(monkeypatch):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = create_engine("sqlite:///:memory:")
    for model in (File, Chat, ChatFile):
        model.__table__.create(engine)
    with Session(engine) as db:
        db.add(Chat(id="chat", user_id="alice", title="Files", chat={}, created_at=1, updated_at=1))
        for file_id in ("first", "second"):
            db.add(File(id=file_id, user_id="alice", filename=f"{file_id}.pdf"))
        db.commit()
        assert len(Chats.insert_chat_files("chat", "prompt-1", ["first"], "alice", db=db)) == 1
        added = Chats.insert_chat_files("chat", "prompt-2", ["first", "second", "second"], "alice", db=db)
        assert [item.file_id for item in added] == ["second"]
        assert {row.file_id: row.message_id for row in db.query(ChatFile)} == {
            "first": "prompt-1", "second": "prompt-2",
        }
    engine.dispose()


def test_moving_files_preserves_all_chat_links_and_updates_only_moved_locations(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    for model in (File, Chat, ChatFile, AgentSession, StorageObject, Folder):
        model.__table__.create(engine)
    root = "/home/user/workspace/.folders/source"
    target = "/home/user/workspace/.folders/target"
    with Session(engine) as db:
        for chat_id in ("original", "branch"):
            db.add(Chat(id=chat_id, user_id="alice", title=chat_id, chat={}, created_at=1, updated_at=2))
            db.add(ChatFile(id=chat_id, user_id="alice", chat_id=chat_id, file_id="image", created_at=1, updated_at=1))
        metadata = {"workspace": {"root": root, "path": "src/image.png"},
                    "library": {"root": root, "path": "src/image.png"},
                    "data": {"destinations": {f"original:{root}": {"path": "src/image.png"}}}}
        db.add(File(id="image", user_id="alice", filename="image.png", path="/uploads/image", meta=metadata))
        db.add(File(id="other-owner", user_id="bob", filename="image.png", meta=metadata))
        db.add(File(id="sibling", user_id="alice", filename="image.png", meta={"workspace": {"root": root, "path": "src-other/image.png"}}))
        db.commit()
        monkeypatch.setattr(agent_files, "get_db", lambda: nullcontext(db))
        agent_files._move_file_locations("alice", root, "src", target, "moved")
        image = db.get(File, "image")
        assert image.path == "/uploads/image"
        assert image.meta["workspace"] == image.meta["library"] == {"root": target, "path": "moved/image.png"}
        assert image.meta["data"]["destinations"] == {f"original:{target}": {
            "path": "moved/image.png", "absolute_path": f"{target}/moved/image.png",
        }}
        assert db.get(File, "other-owner").meta == metadata
        assert db.get(File, "sibling").meta["workspace"]["path"] == "src-other/image.png"
        related = agent_files._source_chats(SimpleNamespace(id="alice"), agent_files.WorkspaceScope("alice", None, None, target), "moved/image.png", None, set())
        assert {chat["id"] for chat in related} == {"original", "branch"}
    engine.dispose()


@pytest.mark.parametrize("rejected", [False, True])
def test_organizing_native_files_streams_the_original_and_preserves_its_url(monkeypatch, tmp_path, rejected):
    engine = create_engine("sqlite:///:memory:")
    File.__table__.create(engine)
    original = tmp_path / "original.png"
    original.write_bytes(b"unchanged-image-bytes")
    root = "/home/user/workspace/.folders/target"
    target = agent_files.WorkspaceScope("alice", None, None, root)
    request = Request({"type": "http", "method": "POST", "path": "/move", "headers": [(b"content-type", b"application/json")], "query_string": b""})
    uploads = []

    async def list_files(*args):
        return {"entries": []}

    async def upload(internal, user, directory, scope):
        form = await internal.form()
        incoming = form["file"]
        uploads.append((incoming.filename, await incoming.read(), directory, scope.root))
        await form.close()
        if rejected:
            raise HTTPException(status_code=413, detail="Quota exceeded")
        return {"path": "images/photo.png"}

    with Session(engine) as db:
        db.add(File(id="image", user_id="alice", filename="photo.png", path=str(original), meta={"content_type": "image/png"}))
        db.commit()
        monkeypatch.setattr(agent_files, "get_db", lambda: nullcontext(db))
        monkeypatch.setattr(agent_files, "_list", list_files)
        monkeypatch.setattr(agent_files, "upload_to_workspace", upload)
        monkeypatch.setattr(agent_files, "Storage", SimpleNamespace(get_file=lambda path: path))
        operation = agent_files._move_stored_file(request, SimpleNamespace(id="alice"), target, "image", "images/photo.png")
        if rejected:
            with pytest.raises(HTTPException) as error:
                asyncio.run(operation)
            assert error.value.status_code == 413
            assert "library" not in db.get(File, "image").meta
        else:
            assert asyncio.run(operation)["destination"] == "images/photo.png"
            assert db.get(File, "image").meta["library"] == {"root": root, "path": "images/photo.png"}
        assert uploads == [("photo.png", b"unchanged-image-bytes", "images", root)]
        assert db.get(File, "image").path == str(original)
        assert original.read_bytes() == b"unchanged-image-bytes"
    engine.dispose()
