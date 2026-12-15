"""Exercise sharing against isolated persisted chats; never production data."""

import asyncio
import base64
import errno
import hashlib
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from starlette.responses import StreamingResponse

from open_webui.internal.db import get_session
from open_webui.models import (
    agents as agent_models,
    chats as chat_models,
    files as file_models,
)
from open_webui.models.agents import AgentSession, AgentWorkspace
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat, ChatFile, Chats
from open_webui.models.cleanup import CleanupJob
from open_webui.models.files import File, Files
from open_webui.models.users import User
from open_webui.routers import chats, dsh_history, files as file_routes
from open_webui.storage import provider
from open_webui.utils import chat_sharing, dsh_file_attachments
from open_webui.utils.auth import get_current_user
from open_webui.utils.agent_workspace import conversation_workspace_path


def entry(seq, kind, data):
    return {"event": {"seq": seq, "time": seq * 1000, "type": kind, "data": data}}


def text_history(answer="Answer"):
    return [
        entry(
            1,
            "user/message",
            {
                "id": "u",
                "source": {"kind": "user"},
                "content": [{"type": "text", "text": "Question"}],
            },
        ),
        entry(
            2,
            "assistant/message",
            {
                "turn": 1,
                "step": 1,
                "message": {
                    "id": "a",
                    "source": {"kind": "model", "model": "gpt-6-astra"},
                    "content": [{"type": "text", "text": answer}],
                },
            },
        ),
    ]


@pytest.fixture
def sharing(monkeypatch, tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'sharing.db'}",
        connect_args={"check_same_thread": False},
    )
    event.listen(
        engine,
        "connect",
        lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"),
    )
    for model in (
        Chat,
        File,
        ChatFile,
        ChatMessage,
        AgentWorkspace,
        AgentSession,
        CleanupJob,
        User,
    ):
        model.__table__.create(engine)

    @contextmanager
    def database(current=None):
        if current is not None:
            yield current
        else:
            with Session(engine, autoflush=False) as db:
                yield db

    for module in (chat_models, file_models, agent_models):
        monkeypatch.setattr(module, "get_db_context", database)
    monkeypatch.setattr(dsh_file_attachments, "get_db", database)
    monkeypatch.setattr(provider, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(chat_sharing, "UPLOAD_DIR", str(tmp_path))
    storage = provider.LocalStorageProvider()
    monkeypatch.setattr(chat_sharing, "Storage", storage)
    monkeypatch.setattr(provider, "Storage", storage)
    monkeypatch.setattr(file_routes, "Storage", storage)
    monkeypatch.setattr(chats, "ENABLE_ADMIN_CHAT_ACCESS", False)
    from open_webui.routers import agent_files
    monkeypatch.setattr(agent_files, "get_db", database)
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda user, project_id, **kwargs:
                        agent_files.WorkspaceScope(str(user.id), None, None,
                                                   conversation_workspace_path(None, str(user.id), kwargs["chat_id"])))
    monkeypatch.setattr(agent_files, "list_workspace_directory", AsyncMock(return_value={"entries": []}))
    from open_webui.routers import dsh_web
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    with database() as db:
        db.add(
            Chat(
                id="source",
                user_id="owner",
                title="Shared title",
                chat={
                    "wangh_surface": "dsh",
                    "harness_session_id": "native",
                    "params": {"secret": "private-config"},
                    "history": {
                        "messages": {"wrong": {"content": "legacy is not authority"}}
                    },
                },
                meta={"private": "private-metadata"},
                pinned=True,
                folder_id="private-folder",
                created_at=1,
                updated_at=2,
            )
        )
        db.flush()
        db.add(
            AgentSession(
                id="binding",
                user_id="owner",
                chat_id="source",
                harness_session_id="native",
                context_state={
                    "workspace_root": conversation_workspace_path(
                        None, "owner", "source"
                    )
                },
                created_at=1,
                updated_at=2,
            )
        )
        db.commit()
    app = FastAPI()
    app.include_router(chats.router, prefix="/api/v1/chats")
    app.include_router(file_routes.router, prefix="/api/v1/files")
    app.state.config = SimpleNamespace(USER_PERMISSIONS={})
    user = SimpleNamespace(id="owner", role="user")
    app.dependency_overrides[get_current_user] = lambda: user

    def session():
        with database() as db:
            yield db

    app.dependency_overrides[get_session] = session
    monkeypatch.setattr(
        chats, "has_permission", lambda _id, key, _permissions: key == "chat.share"
    )
    rpc = AsyncMock(return_value={"events": text_history(), "hasMore": False})
    monkeypatch.setattr(chats, "_conversation_history_rpc", rpc)
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client, user=user, rpc=rpc, database=database, path=tmp_path
        )
    engine.dispose()


def share(fixture):
    response = fixture.client.post("/api/v1/chats/source/share")
    assert response.status_code == 200, response.text
    return response.json()


def test_native_snapshot_does_not_copy_execution_state_and_uses_share_permission(
    sharing,
):
    saved = share(sharing)
    assert saved["meta"] == {}
    assert saved["folder_id"] is None and saved["pinned"] is False
    assert set(saved["chat"]) == {"title", "models", "history", "shared_snapshot"}
    assert [m["content"] for m in saved["chat"]["history"]["messages"].values()] == [
        "Question",
        "Answer",
    ]
    assert saved["chat"]["history"]["currentId"] == "a"
    assert "private-config" not in str(saved) and "private/path" not in str(saved)
    assert sharing.rpc.await_args.args[3] == {"maxMessages": 100}
    assert sharing.client.get("/api/v1/chats/source/export").status_code == 403
    with sharing.database() as db:
        source = db.get(Chat, "source")
        assert source.chat["params"]["secret"] == "private-config"
        assert source.share_id == saved["id"]
        assert source.folder_id == "private-folder" and source.pinned


def test_snapshot_stays_fixed_until_update_and_old_link_is_revoked(sharing):
    first = share(sharing)
    sharing.rpc.return_value = {
        "events": text_history("Later answer"),
        "hasMore": False,
    }
    sharing.user.id = "viewer"
    response = sharing.client.get(f"/api/v1/chats/share/{first['id']}")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json()["chat"]["history"]["messages"]["a"]["content"] == "Answer"
    sharing.rpc.reset_mock()
    response = sharing.client.get(f"/api/v1/chats/share/{first['id']}")
    sharing.rpc.assert_not_awaited()
    sharing.user.id = "owner"
    updated = share(sharing)
    assert updated["id"] == first["id"]
    assert updated["chat"]["history"]["messages"]["a"]["content"] == "Later answer"
    assert sharing.client.delete("/api/v1/chats/source/share").json() is True
    sharing.user.id = "viewer"
    assert sharing.client.get(f"/api/v1/chats/share/{first['id']}").status_code == 401
    sharing.user.id = "owner"
    assert share(sharing)["id"] != first["id"]


def test_share_owner_and_permission_are_checked_before_native_read(
    sharing, monkeypatch
):
    sharing.user.id = "other"
    assert sharing.client.post("/api/v1/chats/source/share").status_code == 404
    sharing.rpc.assert_not_awaited()
    sharing.user.id = "owner"
    monkeypatch.setattr(chats, "has_permission", lambda *args: False)
    assert sharing.client.post("/api/v1/chats/source/share").status_code == 401
    sharing.rpc.assert_not_awaited()


def test_failed_full_history_read_preserves_previous_snapshot(sharing):
    saved = share(sharing)
    sharing.rpc.return_value = {
        "events": text_history("Newer partial"),
        "hasMore": True,
    }
    assert sharing.client.post("/api/v1/chats/source/share").status_code == 503
    sharing.user.id = "viewer"
    result = sharing.client.get(f"/api/v1/chats/share/{saved['id']}").json()
    assert result["chat"]["history"]["messages"]["a"]["content"] == "Answer"


def test_share_reuses_paging_and_applies_cross_page_text_edits(sharing):
    newer = entry(
        3,
        "assistant/text-edit",
        {
            "messageSeq": 2,
            "message": {"id": "a", "content": [{"type": "text", "text": "Edited"}]},
        },
    )
    sharing.rpc.side_effect = [
        {"events": [newer], "hasMore": True},
        {"events": text_history(), "hasMore": False},
    ]
    saved = share(sharing)
    assert saved["chat"]["history"]["messages"]["a"]["content"] == "Edited"
    assert sharing.rpc.await_args_list[1].args[3] == {
        "maxMessages": 100,
        "beforeSeq": 3,
    }


def test_legacy_share_updates_existing_link_with_only_active_branch_attachments(sharing):
    previous_id = "legacy-share"
    with sharing.database() as db:
        source = db.get(Chat, "source")
        db.delete(db.get(AgentSession, "binding"))
        source.chat = {
            "files": [{"id": "draft", "type": "file"}],
            "history": {
                "currentId": "answer",
                "messages": {
                    "question": {
                        "id": "question", "role": "user", "content": "Question",
                        "files": [{"type": "file", "id": "upload", "url": "upload"}],
                    },
                    "answer": {
                        "id": "answer", "parentId": "question", "role": "assistant",
                        "content": "[Result](/api/v1/files/generated/content?download=true)",
                    },
                    "alternate": {
                        "id": "alternate", "parentId": "question", "role": "assistant",
                        "content": "Alternate", "files": [{"id": "other-branch", "type": "file"}],
                    },
                },
            },
        }
        for file_id in ("upload", "generated", "other-branch", "draft"):
            path = sharing.path / file_id
            path.write_bytes(file_id.encode())
            db.add(File(id=file_id, user_id="owner", filename=f"{file_id}.txt", path=str(path), meta={}))
        source.share_id = previous_id
        db.add(Chat(
            id=previous_id, user_id="shared-source", title=source.title, chat=source.chat,
            meta=source.meta, created_at=source.created_at, updated_at=source.updated_at,
        ))
        db.commit()
    sharing.user.id = "viewer"
    previous = sharing.client.get(f"/api/v1/chats/share/{previous_id}")
    assert previous.status_code == 200
    assert "shared_snapshot" not in previous.json()["chat"]
    cloned = sharing.client.post(f"/api/v1/chats/{previous_id}/clone/shared")
    assert cloned.status_code == 200, cloned.text
    copied = cloned.json()
    messages = copied["chat"]["history"]["messages"]
    assert set(messages) == {"question", "answer"}
    assert sharing.client.get(messages["question"]["files"][0]["url"]).content == b"upload"
    assert copied["meta"] == {"shared_chat_copy": True} and copied["folder_id"] is None
    sharing.user.id = "owner"
    saved = share(sharing)
    sharing.rpc.assert_not_awaited()
    assert saved["id"] == previous_id
    assert saved["chat"]["shared_snapshot"] is True
    messages = saved["chat"]["history"]["messages"]
    assert set(messages) == {"question", "answer"}
    upload_url = messages["question"]["files"][0]["url"]
    generated_url = messages["answer"]["content"].removeprefix("[Result](").removesuffix(")")
    assert generated_url.endswith("?attachment=true")
    with sharing.database() as db:
        assets = db.get(Chat, previous_id).meta["shared_snapshot"]["assets"].values()
        assert {asset["file_id"] for asset in assets} == {"upload", "generated"}
    sharing.user.id = "viewer"
    assert sharing.client.get(upload_url).content == b"upload"
    assert sharing.client.get(generated_url).content == b"generated"
    sharing.user.id = "owner"
    assert share(sharing)["id"] == previous_id
    sharing.user.id = "viewer"
    assert sharing.client.get(upload_url).status_code == 404


def test_native_share_downloads_declared_deliverables_and_linked_workspace_files(sharing, monkeypatch):
    from open_webui.routers import dsh_web

    downloaded = []

    async def download(request, chat_id, user):
        path = request.query_params["path"]
        assert request.url.path == "/api/v1/wanglab/dsh/chats/source/_wangh/workspace/download"
        assert chat_id == "source" and user.id == "owner"
        downloaded.append(path)

        async def chunks():
            yield path.encode()

        return StreamingResponse(chunks(), media_type="application/octet-stream")

    monkeypatch.setattr(dsh_web, "download_dsh_chat_workspace_file", download)
    events = text_history(
        "The archive is ready.\n\n"
        "[linked][summary]\n\n[summary]: results/summary%20v1.pdf#L1\n\n"
        "[table](results/table(v2).csv)\n\n"
        "[direct](/api/v1/wanglab/dsh/chats/source/_wangh/workspace/download?path=chart.png)\n\n"
        "`[example](private.txt)`\n\n```markdown\n[example](other-private.txt)\n```"
    )
    events.append(entry(3, "deliverables/presented", {
        "turn": 1, "callId": "present", "files": [{"path": "results/archive.zip"}],
    }))
    sharing.rpc.return_value = {"events": events, "hasMore": False}
    saved = share(sharing)
    assert downloaded == [
        "results/summary v1.pdf", "results/table(v2).csv", "chart.png", "results/archive.zip",
    ]
    message = saved["chat"]["history"]["messages"]["a"]
    assert message["files"][0]["name"] == "archive.zip"
    archive = message["files"][0]["url"]
    assert message["files"][0]["relative_path"] == "results/archive.zip"
    assert "results/summary%20v1.pdf#L1" not in message["content"]
    assert "[example](private.txt)" in message["content"]
    assert "/api/v1/wanglab/dsh/chats/source" not in message["content"]
    sharing.user.id = "viewer"
    assert sharing.client.get(archive).content == b"results/archive.zip"


def test_shared_native_image_is_readable_only_through_exact_active_manifest(sharing):
    data = b"immutable image fixture"
    attachment_id = "sha256:" + hashlib.sha256(data).hexdigest()
    image = {
        "attachmentId": attachment_id,
        "mediaType": "image/png",
        "bytes": len(data),
        "width": 1,
        "height": 1,
        "name": "picture.png",
    }
    events = text_history()
    events[0]["event"]["data"]["content"].append({"type": "image", "attachment": image})

    async def rpc(_chat, _session, method, params):
        if method == "session.history":
            return {"events": events, "hasMore": False}
        assert method == "session.attachment" and params == {"attachment": image}
        return {"attachment": image, "data": base64.b64encode(data).decode()}

    sharing.rpc.side_effect = rpc
    saved = share(sharing)
    url = saved["chat"]["history"]["messages"]["u"]["files"][0]["url"]
    sharing.user.id = "viewer"
    assert sharing.client.get(url).content == data
    assert sharing.client.get(url).headers["cache-control"] == "private, no-store"
    assert sharing.client.get(url.rsplit("/", 1)[0] + "/unknown").status_code == 404
    assert (
        sharing.client.get(
            f"/api/v1/chats/source/preview/attachments/{attachment_id}"
        ).status_code
        == 404
    )
    sharing.user.id = "owner"
    assert sharing.client.delete("/api/v1/chats/source/share").json() is True
    sharing.user.id = "viewer"
    assert sharing.client.get(url).status_code == 404


def test_generated_file_links_and_native_upload_are_shared_without_later_file_grants(
    sharing,
):
    data = b"first attachment"
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    path = sharing.path / "retained.txt"
    path.write_bytes(data)
    with sharing.database() as db:
        db.add(
            File(
                id="retained",
                user_id="owner",
                filename="retained.txt",
                path=str(path),
                meta={
                    "name": "retained.txt",
                    "size": len(data),
                    "content_type": "text/plain",
                    "data": {
                        "native_receipt_id": "receipt",
                        "native_file_ref": {
                            "attachmentId": digest,
                            "name": "retained.txt",
                            "bytes": len(data),
                        },
                    },
                },
            )
        )
        db.flush()
        db.add(
            ChatFile(
                id="retention",
                user_id="owner",
                chat_id="source",
                file_id="retained",
                created_at=1,
                updated_at=1,
            )
        )
        db.commit()
    events = text_history("[Download](/api/v1/files/retained/content?attachment=true)")
    events[0]["event"]["data"]["content"].extend(
        [
            {
                "type": "file",
                "attachment": {
                    "attachmentId": digest,
                    "name": "retained.txt",
                    "bytes": len(data),
                },
            },
            {
                "type": "text",
                "text": '<wangh-workspace-file>{"name":"retained.txt","path":"/private/path"}</wangh-workspace-file>',
            },
        ]
    )
    sharing.rpc.return_value = {"events": events, "hasMore": False}
    saved = share(sharing)
    message = saved["chat"]["history"]["messages"]["u"]
    url = message["files"][0]["url"]
    assert message["files"][0]["type"] == "workspace_file"
    assert "/private/path" not in str(saved) and "native_file_ref" not in str(saved)
    assert url in saved["chat"]["history"]["messages"]["a"]["content"]
    with sharing.database() as db:
        assert Chats.get_shared_chats_by_file_id("retained", db=db) == []
        assert (
            db.query(ChatFile)
            .filter_by(chat_id=saved["id"], file_id="retained")
            .count()
            == 1
        )
    sharing.user.id = "viewer"
    response = sharing.client.get(url)
    assert response.content == data
    assert response.headers["content-disposition"].startswith("attachment;")
    sharing.user.id = "owner"
    sharing.client.delete("/api/v1/chats/source/share")
    with sharing.database() as db:
        assert db.get(File, "retained") is not None
        assert db.query(ChatFile).filter_by(chat_id="source").count() == 1


def test_delete_or_unshare_during_preparation_cannot_resurrect_a_share(
    sharing, monkeypatch
):
    first = share(sharing)
    preparing = chat_sharing.prepare_shared_snapshot

    async def revoke(*args):
        result = await preparing(*args)
        assert Chats.delete_shared_chat_by_chat_id("source")
        return result

    monkeypatch.setattr(chat_sharing, "prepare_shared_snapshot", revoke)
    assert sharing.client.post("/api/v1/chats/source/share").status_code == 409
    assert sharing.client.get(f"/api/v1/chats/share/{first['id']}").status_code == 401
    with sharing.database() as db:
        assert db.get(Chat, "source").share_id is None


def test_shared_clone_detaches_private_snapshot_metadata(sharing):
    saved = share(sharing)
    sharing.user.id = "viewer"
    result = sharing.client.post(f"/api/v1/chats/{saved['id']}/clone/shared")
    assert result.status_code == 200, result.text
    assert result.json()["meta"] == {} and result.json()["folder_id"] is None
    assert "shared_snapshot" not in result.json()["chat"]
    assert "harness_session_id" not in result.json()["chat"]


def test_shared_clone_uses_personal_file_storage_without_exporting_to_workspace(sharing, monkeypatch):
    from open_webui.routers import agent_files
    from open_webui.utils.agent_workspace import general_workspace_path

    original = sharing.path / "quota-fixture"
    content = b"Attached presentation"
    original.write_bytes(content)
    with sharing.database() as db:
        db.add(File(id=original.name, user_id="owner", filename="slides.pptx",
                    path=str(original), meta={}))
        db.commit()
    sharing.rpc.return_value = {
        "events": text_history(f"[Slides](/api/v1/files/{original.name}/content)"),
        "hasMore": False,
    }
    saved = share(sharing)
    sharing.user.id = "viewer"
    assert sharing.client.post(f"/api/v1/chats/{saved['id']}/clone/shared").status_code == 200

    general = general_workspace_path("viewer")
    existing_roots = AsyncMock(return_value=set())
    quota_storage = AsyncMock(return_value={
        "quota_bytes": 100, "quota_used_bytes": 90,
        "scopes": {general: {"used_bytes": 4, "deleted_bytes": 0}},
    })
    monkeypatch.setattr(agent_files, "get_db", sharing.database)
    monkeypatch.setattr(agent_files, "Storage", provider.Storage)
    monkeypatch.setattr(agent_files.Folders, "get_folders_by_user_id", lambda _: [])
    monkeypatch.setattr(agent_files.Projects, "get_projects_by_user_id", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(agent_files, "_existing_chat_roots", existing_roots)
    monkeypatch.setattr(agent_files, "workspace_writing_bytes", lambda _: 10)
    monkeypatch.setattr(agent_files, "workspace_storage_batch", quota_storage)
    overview = asyncio.run(agent_files.workspace_overview(None, sharing.user))
    quota_storage.assert_awaited_once_with(None, sharing.user, [general])
    assert overview["personal_files"]["stored_bytes"] == len(content)
    assert overview["personal_bytes"] == len(content) + 4
    assert overview["quota_used_bytes"] == 100
    assert overview["available_bytes"] == 0


@pytest.mark.parametrize("operation", ["revoke", "delete_source", "delete_clone"])
def test_shared_clone_has_private_attachment_bytes_and_independent_lifetimes(
    sharing, monkeypatch, operation,
):
    from pathlib import Path
    from open_webui.routers import dsh_web

    upload_bytes = b"Original source document"
    ppt_bytes = b"Independent presentation"
    image_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/R5cAAAAASUVORK5CYII="
    )
    original = sharing.path / "original-upload"
    original.write_bytes(upload_bytes)
    with sharing.database() as db:
        db.add(File(id="original-upload", user_id="owner", filename="notes.txt", path=str(original),
                    data={"content": "Extracted text", "private": "original metadata"},
                    meta={"name": "notes.txt", "size": len(upload_bytes), "content_type": "text/plain"}))
        db.commit()

    async def download(request, *_args):
        assert request.query_params["path"] == "slides.pptx"

        async def chunks():
            yield ppt_bytes

        return StreamingResponse(chunks(), media_type="application/octet-stream")

    monkeypatch.setattr(dsh_web, "download_dsh_chat_workspace_file", download)
    image = {
        "attachmentId": "sha256:" + hashlib.sha256(image_bytes).hexdigest(),
        "mediaType": "image/png", "bytes": len(image_bytes),
        "width": 1, "height": 1, "name": "image.png",
    }
    events = text_history("[Slides](slides.pptx)\n[Notes](/api/v1/files/original-upload/content?attachment=true)")
    events[0]["event"]["data"]["content"].append({"type": "image", "attachment": image})
    events.append(entry(3, "deliverables/presented", {
        "turn": 1, "callId": "present", "files": [{"path": "slides.pptx"}],
    }))

    async def rpc(_chat, _session, method, _params):
        if method == "session.history":
            return {"events": events, "hasMore": False}
        return {"attachment": image, "data": base64.b64encode(image_bytes).decode()}

    sharing.rpc.side_effect = rpc
    saved = share(sharing)
    sharing.user.id = "viewer"
    response = sharing.client.post(f"/api/v1/chats/{saved['id']}/clone/shared")
    assert response.status_code == 200, response.text
    copied = response.json()
    assert copied["user_id"] == "viewer" and copied["share_id"] is None
    messages = copied["chat"]["history"]["messages"]
    presenter = messages["a"]["files"][0]
    picture = messages["u"]["files"][0]
    assert presenter["name"] == "slides.pptx" and picture["name"] == "image.png"
    assert presenter["url"] in messages["a"]["content"]
    assert "/api/v1/chats/share/" not in str(copied)
    assert "original-upload" not in str(copied)
    with sharing.database() as db:
        source_ids = {item["file_id"] for item in db.get(Chat, saved["id"]).meta["shared_snapshot"]["assets"].values()
                      if item["kind"] == "stored_file"}
        records = {record.filename: record for record in db.query(File).filter_by(user_id="viewer")}
        assert set(records) == {"notes.txt", "slides.pptx", "image.png"}
        for name, expected in {"notes.txt": upload_bytes, "slides.pptx": ppt_bytes, "image.png": image_bytes}.items():
            record = records[name]
            assert record.id not in source_ids
            assert Path(record.path).read_bytes() == expected
            assert record.meta["data"] == {
                "chat_id": copied["id"], "shared_chat_copy": True,
                **({"relative_path": "slides.pptx"} if name == "slides.pptx" else {}),
            }
            assert db.query(ChatFile).filter_by(chat_id=copied["id"], file_id=record.id, user_id="viewer").count() == 1
        assert records["notes.txt"].data == {"content": "Extracted text"}
        urls = {name: f"/api/v1/files/{record.id}/content" for name, record in records.items()}
        assert f"{urls['notes.txt']}?attachment=true" in messages["a"]["content"]
        original_slide_path = next(db.get(File, item).path for item in source_ids if item != "original-upload")
        assert records["slides.pptx"].path != original_slide_path
        assert db.query(ChatMessage).filter_by(chat_id=copied["id"], user_id="viewer").count() == 2

    cloned = Chats.get_chat_by_id_and_user_id(copied["id"], "viewer")
    history_files, images = dsh_history._historical_assets(cloned, sharing.user)
    imported = dsh_history.history_events(cloned, "model", files=history_files, images=images)
    assert "openwebui:viewer:" + picture["id"] in str(imported)
    assert urls["slides.pptx"] in str(imported)
    slide_response = sharing.client.get(urls["slides.pptx"])
    assert slide_response.content == ppt_bytes
    assert slide_response.headers["content-disposition"].startswith("attachment;")
    assert slide_response.headers["x-content-type-options"] == "nosniff"
    image_response = sharing.client.get(urls["image.png"])
    assert image_response.content == image_bytes
    assert image_response.headers["content-disposition"].startswith("inline;")
    assert sharing.client.get(urls["notes.txt"]).content == upload_bytes
    assert sharing.client.get("/api/v1/files/original-upload/content").status_code == 404

    sharing.user.id = "another-viewer"
    assert sharing.client.get(urls["slides.pptx"]).status_code == 404
    assert sharing.client.get(f"/api/v1/chats/{copied['id']}").status_code == 401
    public_slide = saved["chat"]["history"]["messages"]["a"]["files"][0]["url"]
    assert sharing.client.get(public_slide).content == ppt_bytes
    sharing.user.id = "owner"
    assert sharing.client.get(urls["slides.pptx"]).status_code == 404
    if operation == "revoke":
        assert sharing.client.delete("/api/v1/chats/source/share").json() is True
    elif operation == "delete_source":
        assert Chats.delete_chat_by_id_and_user_id("source", "owner")
    else:
        assert Chats.delete_chat_by_id_and_user_id(copied["id"], "viewer")
        assert sharing.client.get(public_slide).content == ppt_bytes
        assert original.read_bytes() == upload_bytes

    sharing.user.id = "viewer"
    if operation == "delete_clone":
        assert all(sharing.client.get(url).status_code == 404 for url in urls.values())
        with sharing.database() as db:
            assert db.query(File).filter_by(user_id="viewer").count() == 0
            assert db.query(CleanupJob).filter_by(kind="file").count() == 3
    else:
        assert sharing.client.get(public_slide).status_code == 404
        assert sharing.client.get(urls["slides.pptx"]).content == ppt_bytes
        assert sharing.client.get(urls["notes.txt"]).content == upload_bytes
        assert sharing.client.get(urls["image.png"]).content == image_bytes


@pytest.mark.parametrize("failure", ["revoked", "size_limit", "missing_asset", "disk_quota"])
def test_clone_discards_staged_files_after_failure(sharing, monkeypatch, failure):
    path = sharing.path / "intact"
    second = sharing.path / "second"
    original_bytes = b"exact original"
    path.write_bytes(original_bytes)
    second.write_bytes(original_bytes)
    with sharing.database() as db:
        for file_path in (path, second):
            db.add(File(id=file_path.name, user_id="owner", filename=f"{file_path.name}.txt",
                        path=str(file_path), meta={}))
        db.commit()
    sharing.rpc.return_value = {
        "events": text_history("[one](/api/v1/files/intact/content)\n[two](/api/v1/files/second/content)"),
        "hasMore": False,
    }
    saved = share(sharing)
    if failure == "revoked":
        persist = Chats.save_shared_chat_clone

        def revoke(*args, **kwargs):
            assert Chats.delete_shared_chat_by_chat_id("source")
            return persist(*args, **kwargs)

        monkeypatch.setattr(Chats, "save_shared_chat_clone", revoke)
        expected = 409
    elif failure == "size_limit":
        monkeypatch.setattr(chat_sharing, "MAX_SHARED_ASSET_BYTES", len(original_bytes))
        expected = 413
    elif failure == "disk_quota":
        open_file = chat_sharing.os.open
        copy_count = 0

        def disk_quota(path, flags, *args):
            nonlocal copy_count
            if getattr(path, "parent", None) == sharing.path and flags & chat_sharing.os.O_EXCL:
                copy_count += 1
                if copy_count == 2:
                    raise OSError(errno.EDQUOT, "Disk quota exceeded")
            return open_file(path, flags, *args)

        monkeypatch.setattr(chat_sharing.os, "open", disk_quota)
        expected = 507
    else:
        second.unlink()
        expected = 404
    before = set(sharing.path.iterdir())
    sharing.user.id = "viewer"
    response = sharing.client.post(f"/api/v1/chats/{saved['id']}/clone/shared")
    assert response.status_code == expected
    assert set(sharing.path.iterdir()) == before
    with sharing.database() as db:
        assert db.query(Chat).filter_by(user_id="viewer").count() == 0
        assert db.query(File).filter_by(user_id="viewer").count() == 0


@pytest.mark.parametrize("operation", ["revoke", "unshare_all", "delete_source"])
def test_captured_workspace_bytes_are_frozen_and_cleanup_tracks_only_the_copy(
    sharing, monkeypatch, operation
):
    from open_webui.routers import dsh_web

    data = {"bytes": b"original artifact"}

    async def download(*_args):
        async def chunks():
            yield data["bytes"]

        return StreamingResponse(chunks(), media_type="text/plain")

    monkeypatch.setattr(dsh_web, "download_dsh_chat_workspace_file", download)
    sharing.rpc.return_value = {
        "events": text_history(
            "[Artifact](/api/v1/dsh/chats/source/_wangh/workspace/download?path=report.txt)"
        ),
        "hasMore": False,
    }
    saved = share(sharing)
    with sharing.database() as db:
        asset = next(
            iter(db.get(Chat, saved["id"]).meta["shared_snapshot"]["assets"].values())
        )
        copied_id = asset["file_id"]
        assert db.get(File, copied_id).meta["data"]["chat_id"] == saved["id"]
    data["bytes"] = b"edited later"
    url = saved["chat"]["history"]["messages"]["a"]["content"].split("](")[1][:-1]
    sharing.user.id = "viewer"
    assert sharing.client.get(url).content == b"original artifact"
    sharing.user.id = "owner"
    if operation == "revoke":
        assert sharing.client.delete("/api/v1/chats/source/share").json() is True
    elif operation == "unshare_all":
        assert Chats.unshare_all_chats_by_user_id("owner")
    else:
        assert Chats.delete_chat_by_id_and_user_id("source", "owner")
    assert sharing.client.get(url).status_code == 404
    with sharing.database() as db:
        assert db.get(File, copied_id) is None
        assert db.query(CleanupJob).filter_by(kind="file").count() == 1
        if operation != "delete_source":
            assert db.get(Chat, "source") is not None


@pytest.mark.parametrize("operation", ["revoke", "unshare_all", "delete_source"])
def test_owner_original_without_source_link_is_never_deleted_by_sharing(
    sharing, operation
):
    original = sharing.path / "original.txt"
    original.write_bytes(b"owner original")
    with sharing.database() as db:
        db.add(
            File(
                id="original",
                user_id="owner",
                filename="original.txt",
                path=str(original),
                meta={"name": "original.txt", "content_type": "text/plain", "size": 14},
            )
        )
        db.commit()
    sharing.rpc.return_value = {
        "events": text_history("[Download](/api/v1/files/original/content)"),
        "hasMore": False,
    }
    saved = share(sharing)
    with sharing.database() as db:
        assert (
            db.query(ChatFile).filter_by(chat_id="source", file_id="original").count()
            == 0
        )
        assert (
            db.query(ChatFile)
            .filter_by(chat_id=saved["id"], file_id="original")
            .count()
            == 1
        )
    if operation == "revoke":
        assert sharing.client.delete("/api/v1/chats/source/share").json() is True
    elif operation == "unshare_all":
        assert Chats.unshare_all_chats_by_user_id("owner")
    else:
        assert Chats.delete_chat_by_id_and_user_id("source", "owner")
    with sharing.database() as db:
        assert db.get(File, "original") is not None
        assert db.query(CleanupJob).filter_by(kind="file").count() == 0
    assert original.read_bytes() == b"owner original"


def test_overlapping_updates_clean_the_actual_replaced_version(sharing):
    import asyncio

    saved = share(sharing)
    share_id = saved["id"]
    versions = {}
    with sharing.database() as db:
        for label in ("A", "B"):
            path = sharing.path / label
            path.write_bytes(label.encode())
            db.add(
                File(
                    id=label,
                    user_id="shared-source",
                    filename=label,
                    path=str(path),
                    data={
                        "shared_snapshot": True,
                        "source_chat_id": "source",
                        "owning_share_id": share_id,
                    },
                    meta={},
                )
            )
            versions[label] = {
                "shared_snapshot": {
                    "version": 1,
                    "source_chat_id": "source",
                    "share_id": share_id,
                    "assets": {
                        label: {
                            "kind": "stored_file",
                            "file_id": label,
                            "owned_copy": True,
                        }
                    },
                }
            }
        db.commit()
    # Both callers prepared against the same share id; commit order defines
    # which assets become obsolete, not their earlier metadata reads.
    first, previous = Chats.save_shared_chat_snapshot(
        "source", "owner", share_id, share_id, saved["chat"], versions["A"]
    )
    second, replaced = Chats.save_shared_chat_snapshot(
        "source", "owner", share_id, share_id, saved["chat"], versions["B"]
    )
    assert first.id == second.id == share_id
    assert replaced == versions["A"] and previous != replaced
    asyncio.run(chat_sharing.cleanup_shared_snapshot_assets(replaced))
    with sharing.database() as db:
        assert db.get(File, "A") is None
        assert db.get(File, "B") is not None
        queued = [job.payload["path"] for job in db.query(CleanupJob).filter_by(kind="file")]
    assert queued == [str(sharing.path / "A")]
    assert (sharing.path / "B").read_bytes() == b"B"


@pytest.mark.parametrize("interrupt_copy", [False, True])
def test_workspace_snapshot_and_clone_open_keep_unlinked_files_and_relative_paths(sharing, monkeypatch, interrupt_copy):
    from pathlib import Path
    from starlette.requests import Request
    from open_webui.routers import agent_files, dsh_attachments, dsh_web

    contents = {'fig1/panel.png': b'panel image', 'source/main.tex': b'latex source'}
    async def listing(_request, user, directory, scope):
        assert user.id == 'owner' and scope.root.endswith(conversation_workspace_path(None, 'owner', 'source'))
        if directory == '.':
            return {'entries': [{'name': name, 'path': name, 'type': 'directory'} for name in ('fig1', 'source')]}
        return {'entries': [{'name': Path(path).name, 'path': path, 'type': 'file'} for path in contents if path.startswith(directory + '/')]}
    async def download(request, chat_id, user):
        assert chat_id == 'source' and user.id == 'owner'
        async def chunks():
            yield contents[request.query_params['path']]
        return StreamingResponse(chunks())
    monkeypatch.setattr(agent_files, 'list_workspace_directory', listing)
    monkeypatch.setattr(dsh_web, 'download_dsh_chat_workspace_file', download)
    saved = share(sharing)
    assert len(saved['chat']['files']) == 2
    sharing.user.id = 'viewer'
    cloned = sharing.client.post(f"/api/v1/chats/{saved['id']}/clone/shared")
    assert cloned.status_code == 200, cloned.text
    cloned_id = cloned.json()['id']
    with sharing.database() as db:
        copies = db.query(File).filter_by(user_id='viewer').all()
        assert {row.meta['data']['relative_path']: Path(row.path).read_bytes() for row in copies} == contents
    context = SimpleNamespace(chat_id=cloned_id, chat=Chats.get_chat_by_id(cloned_id),
                              session=SimpleNamespace(model_id='test'), workspace_root=str(sharing.path / 'receiver'))
    monkeypatch.setattr(dsh_history, 'get_db', sharing.database)
    monkeypatch.setattr(dsh_attachments, 'get_db', sharing.database)
    monkeypatch.setattr(dsh_web, '_resolve_scoped_surface_context', AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, '_current_folder_file_scope', AsyncMock(return_value=None))
    monkeypatch.setattr(dsh_web, '_embedded_workspace_binding', AsyncMock(return_value={}))
    monkeypatch.setattr(chats, '_chat_response_payload', lambda chat, **kw: chat.model_dump())
    uploaded = []
    interrupted = False
    async def upload(request, user, selected):
        nonlocal interrupted
        if interrupt_copy and len(uploaded) == 1 and not interrupted:
            interrupted = True
            raise RuntimeError("temporary upload failure")
        assert user.id == 'viewer'
        async with request.form() as form:
            file = form['file']
            path = Path(request.query_params['directory']) / file.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(await file.read())
            uploaded.append(path)
            return {'path': str(path.relative_to(context.workspace_root)), 'size': path.stat().st_size}
    monkeypatch.setattr(dsh_web, '_upload_dsh_workspace_file', upload)
    request = Request({'type': 'http', 'method': 'POST', 'path': '/', 'headers': [], 'query_string': b''})
    if interrupt_copy:
        with pytest.raises(RuntimeError, match="temporary upload failure"):
            asyncio.run(dsh_history._opened_chat(request, sharing.user, context))
        assert len(uploaded) == 1
        context.chat = Chats.get_chat_metadata_by_id_and_user_id(cloned_id, "viewer")
    asyncio.run(dsh_history._opened_chat(request, sharing.user, context))
    assert len(uploaded) == 2
    for path in uploaded:
        assert path.read_bytes() == contents[str(path.relative_to(context.workspace_root))]
    uploaded[0].unlink()
    context.chat = Chats.get_chat_by_id(cloned_id)
    asyncio.run(dsh_history._opened_chat(request, sharing.user, context))
    assert len(uploaded) == 2 and not uploaded[0].exists()


def test_folder_share_limits_legacy_and_new_assets_to_conversation_references(sharing, monkeypatch):
    from open_webui.routers import agent_files, dsh_web

    with sharing.database() as db:
        prior = db.get(Chat, "source")
        prior.folder_id = None
        db.commit()

    contents = {"left/report.txt": b"left", "right/report.txt": b"right", "sibling.txt": b"private"}
    native_root = conversation_workspace_path(None, "owner", "source")
    folder = agent_files.WorkspaceScope("owner", None, None, "/home/user/workspace/.folders/fixture", folder_id="fixture")
    archive = AsyncMock(return_value=[(path, {"type": "file"}) for path in contents])
    monkeypatch.setattr(agent_files, "_workspace_archive_entries", archive)
    downloads = []

    async def download(request, *_):
        path = request.query_params["path"]
        relative = path.removeprefix(f"{folder.root}/").removeprefix(f"{native_root}/").removeprefix(".folder-files/")
        downloads.append(relative)

        async def chunks():
            yield contents[relative]

        return StreamingResponse(chunks())

    monkeypatch.setattr(dsh_web, "download_dsh_chat_workspace_file", download)
    initial = text_history("[Left](left/report.txt) [Right](right/report.txt)")
    sharing.rpc.return_value = {"events": initial, "hasMore": False}
    previous = share(sharing)
    with sharing.database() as db:
        snapshot = db.get(Chat, previous["id"])
        snapshot.meta = {"shared_snapshot": {**snapshot.meta["shared_snapshot"], "version": 1}}
        db.get(Chat, "source").folder_id = "fixture"
        db.commit()
    old = {file["relative_path"]: file["url"] for file in previous["chat"]["files"]}
    sharing.user.id = "viewer"
    previous_payload = sharing.client.get(f"/api/v1/chats/share/{previous['id']}").json()["chat"]
    assert {file["relative_path"] for file in previous_payload["files"]} == {"left/report.txt", "right/report.txt"}
    assert sharing.client.get(old["sibling.txt"]).status_code == 404
    assert sharing.client.get(old["left/report.txt"]).content == b"left"
    copied = sharing.client.post(f"/api/v1/chats/{previous['id']}/clone/shared")
    assert copied.status_code == 200, copied.text
    assert {file["relative_path"] for file in copied.json()["chat"]["files"]} == {"left/report.txt", "right/report.txt"}

    sharing.user.id = "owner"
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: folder)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=folder))
    archive.reset_mock()
    downloads.clear()
    updated = text_history(
        f"[Left](.folder-files/left/report.txt) [Again]({folder.root}/left/report.txt) "
        f"[Right]({native_root}/.folder-files/right/report.txt)"
    )
    sharing.rpc.return_value = {"events": updated, "hasMore": False}
    saved = share(sharing)
    archive.assert_not_awaited()
    assert downloads == ["left/report.txt", "right/report.txt"]
    files = {file["relative_path"]: file["url"] for file in saved["chat"]["files"]}
    answer = saved["chat"]["history"]["messages"]["a"]["content"]
    assert answer.count(files["left/report.txt"]) == 2
    assert answer.count(files["right/report.txt"]) == 1
