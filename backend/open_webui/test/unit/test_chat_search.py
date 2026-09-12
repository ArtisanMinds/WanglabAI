from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models import chats as chat_models
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat, Chats
from open_webui.routers import chats, dsh_web, files
from open_webui.models.files import FileModel
from open_webui.storage import provider


def test_search_matches_native_history_and_keeps_harness_matches_user_scoped(monkeypatch):
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    ChatMessage.__table__.create(engine)
    with Session(engine) as db:
        for chat_id, user_id, payload in [
            ("legacy", "owner", {"history": {"messages": {"m": {"content": "specific phrase"}}}}),
            ("native", "owner", {"wangh_surface": "dsh"}),
            ("foreign", "other", {"wangh_surface": "dsh"}),
        ]:
            db.add(Chat(id=chat_id, user_id=user_id, title="Title", chat=payload, created_at=1, updated_at=1))
        db.commit()
        monkeypatch.setattr(chat_models, "get_db_context", lambda _: nullcontext(db))
        monkeypatch.setattr(chat_models.Folders, "search_folders_by_names", lambda *_args: [])
        result = Chats.get_chats_by_user_id_and_search_text(
            "owner", "specific phrase", db=db, matched_chat_ids=["native", "foreign"]
        )
        assert {chat.id for chat in result} == {"legacy", "native"}
    engine.dispose()


@pytest.mark.asyncio
async def test_harness_search_uses_current_session_and_filters_foreign_worker_hits(monkeypatch):
    monkeypatch.setattr(Chats, "get_harness_search_sessions", lambda user_id, **_kwargs: [
        {"chat_id": "chat-a", "session_id": "edited-a", "context_state": {}},
        {"chat_id": "chat-b", "session_id": "session-b", "context_state": {}},
    ])
    monkeypatch.setattr(chats, "select_harness_worker", lambda *_args, **_kwargs: "http://worker-a")
    monkeypatch.setattr(chats, "harness_worker_headers", lambda: {})
    rpc = AsyncMock(return_value={"items": [
        {"sessionId": "edited-a", "snippet": "Visible answer"},
        {"sessionId": "old-a", "snippet": "Replaced answer"},
        {"sessionId": "foreign", "snippet": "Other user"},
    ]})
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    assert await chats._search_harness_chats("owner", "answer") == {"chat-a": "Visible answer"}
    assert rpc.call_args.args[2] == {"query": "answer", "sessionIds": ["edited-a", "session-b"]}


@pytest.mark.asyncio
async def test_missing_original_file_keeps_extracted_text_and_does_not_rewrite_record(monkeypatch, tmp_path):
    monkeypatch.setattr(provider, "UPLOAD_DIR", str(tmp_path))
    original = FileModel(
        id="document", user_id="owner", filename="document.docx",
        path=str(tmp_path / "absent.docx"), data={"content": "Retained extraction"},
        meta={"content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
        created_at=1, updated_at=1,
    )
    monkeypatch.setattr(files.Files, "get_file_by_id", lambda *_args, **_kwargs: original)
    result = await files.get_file_by_id("document", SimpleNamespace(id="owner", role="user"), db=object())
    assert result.meta["content_available"] is False
    assert result.data["content"] == "Retained extraction"
    assert "content_available" not in original.meta


def test_local_file_size_only_counts_present_uploads(monkeypatch, tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "empty.txt").touch()
    (uploads / "data.txt").write_bytes(b"actual bytes")
    (tmp_path / "outside.txt").write_bytes(b"outside upload storage")
    (uploads / "link.txt").symlink_to(tmp_path / "outside.txt")
    monkeypatch.setattr(provider, "UPLOAD_DIR", str(uploads))
    size = provider.LocalStorageProvider.get_file_size
    assert size(str(uploads / "empty.txt")) == 0
    assert size(str(uploads / "data.txt")) == 12
    assert size(str(uploads / "absent.txt")) is None
    assert size(str(tmp_path / "outside.txt")) is None
    assert size(str(uploads / "link.txt")) is None
