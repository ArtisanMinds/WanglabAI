import asyncio
import base64
import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException, Request
from starlette.responses import StreamingResponse

from open_webui.utils import chat_sharing as sharing


@pytest.fixture
def context(monkeypatch, tmp_path):
    records, downloads, retained = {}, [], {"current": None}

    class Files:
        @staticmethod
        def get_file_by_id(file_id):
            return records.get(file_id)

        @staticmethod
        def insert_new_file(owner, form):
            record = SimpleNamespace(user_id=owner, **form.model_dump())
            records[record.id] = record
            return record

        @staticmethod
        def delete_file_by_id(file_id):
            records.pop(file_id, None)
            return True

    class Storage:
        get_file = staticmethod(lambda path: path)

        @staticmethod
        def upload_file(source, name, tags):
            data = source.read()
            path = tmp_path / name
            path.write_bytes(data)
            return data, str(path)

        @staticmethod
        def delete_file(path):
            from pathlib import Path

            Path(path).unlink(missing_ok=True)

    async def download(request, chat_id, user):
        downloads.append((request, chat_id, user))
        value = context.workspace

        async def chunks():
            for chunk in value["chunks"]:
                yield chunk

        response = StreamingResponse(
            chunks(),
            status_code=value.get("status", 200),
            headers=value.get("headers", {}),
        )
        response.upstream = SimpleNamespace(release=lambda: value.update(released=True))
        return response

    monkeypatch.setattr(sharing, "Files", Files)
    monkeypatch.setattr(sharing, "Storage", Storage)
    from open_webui.models.chats import Chats

    monkeypatch.setattr(
        Chats,
        "get_shared_chat_metadata_by_share_id",
        lambda _id: retained["current"],
    )
    from open_webui.routers import agent_files, dsh_web
    from open_webui.utils.agent_workspace import conversation_workspace_path

    root = conversation_workspace_path(None, "owner", "chat")

    monkeypatch.setattr(
        agent_files,
        "_workspace_scope",
        lambda *_args, **_kwargs: agent_files.WorkspaceScope("owner", None, None, root),
    )

    async def empty_workspace(*_args, **_kwargs):
        return []

    monkeypatch.setattr(agent_files, "_workspace_archive_entries", empty_workspace)
    monkeypatch.setattr(dsh_web, "download_dsh_chat_workspace_file", download)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    monkeypatch.setattr(sharing, "owned_private_root", lambda *_args: root)

    def original(file_id="image", owner="owner", name="image.png", data=b"original"):
        path = tmp_path / file_id
        path.write_bytes(data)
        record = SimpleNamespace(
            id=file_id,
            user_id=owner,
            filename=name,
            path=str(path),
            data={},
            meta={"name": name, "content_type": "image/png", "size": len(data)},
        )
        records[file_id] = record
        return record

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "server": ("app.test", 443),
            "path": "/api/v1/chats/chat/share",
            "root_path": "",
            "query_string": b"",
            "headers": [(b"host", b"app.test"), (b"range", b"bytes=1-2")],
            "app": SimpleNamespace(),
        }
    )
    context = SimpleNamespace(
        request=request,
        user=SimpleNamespace(id="owner"),
        chat=SimpleNamespace(
            id="chat", title="Shared conversation", meta={"secret": "credential"}
        ),
        session=SimpleNamespace(harness_session_id="private-session", user_id="owner", context_state={"workspace_root": root}),
        records=records,
        original=original,
        downloads=downloads,
        retained=retained,
        workspace={
            "chunks": [b"before edit"],
            "headers": {"content-type": "text/plain"},
        },
    )
    return context


def prepare(context, messages):
    return asyncio.run(
        sharing.prepare_shared_snapshot(
            context.request,
            context.user,
            context.chat,
            context.session,
            messages,
            "share-id",
        )
    )


def test_owned_generated_images_are_rewritten_deduplicated_and_detached(context):
    context.original()
    url = "/api/v1/files/image/content"
    payload, metadata = prepare(
        context,
        [
            {"id": "u", "role": "user", "content": "Draw it", "private": "not shared"},
            {
                "id": "a",
                "role": "assistant",
                "model": "image-model",
                "content": f"![Image]({url})\n[Download]({url}?attachment=true)",
                "reasoning": f"https://app.test{url}",
                "tools": [
                    {
                        "id": "t",
                        "name": "Images",
                        "status": "completed",
                        "content": url,
                        "files": [{"type": "image", "url": url}],
                    }
                ],
            },
        ],
    )
    history = payload["history"]
    assert "messages" not in payload
    assert history["currentId"] == "a"
    assert history["messages"]["u"]["childrenIds"] == ["a"]
    assert history["messages"]["a"]["parentId"] == "u"
    assert payload["models"] == ["image-model"]
    assert payload["shared_snapshot"] is True
    assert "private" not in history["messages"]["u"]
    asset_key, asset = next(iter(metadata["shared_snapshot"]["assets"].items()))
    shared_url = f"/api/v1/chats/share/share-id/assets/{asset_key}"
    assert len(metadata["shared_snapshot"]["assets"]) == 1
    assert asset["file_id"] == "image" and not asset.get("owned_copy")
    assert (
        history["messages"]["a"]["content"]
        == f"![Image]({shared_url})\n[Download]({shared_url}?attachment=true)"
    )
    assert history["messages"]["a"]["reasoning"] == shared_url
    assert history["messages"]["a"]["tools"][0]["files"][0]["url"] == shared_url


def test_native_upload_reference_uses_exact_owner_lookup_and_removes_path_marker(
    context, monkeypatch
):
    original = context.original(name="notes.txt")
    original.meta["content_type"] = "text/plain"
    reference = {
        "attachmentId": "sha256:" + hashlib.sha256(b"original").hexdigest(),
        "name": "notes.txt",
        "bytes": 8,
    }
    calls = []

    def lookup(owner, refs):
        calls.append((owner, refs))
        return [(original, reference)]

    monkeypatch.setattr(sharing, "lookup_owned_native_attachment_refs", lookup)
    payload, _ = prepare(
        context,
        [
            {
                "id": "u",
                "role": "user",
                "content": 'Review\n<wangh-workspace-file>{"name":"notes.txt","path":"/workspace/private"}</wangh-workspace-file>\n',
                "files": [
                    {
                        "type": "workspace_file",
                        "name": "notes.txt",
                        "size": 8,
                        "native_file_ref": reference,
                    }
                ],
            }
        ],
    )
    message = payload["history"]["messages"]["u"]
    assert message["content"] == "Review"
    assert calls == [("owner", [reference])]
    assert message["files"][0]["type"] == "workspace_file"
    assert "native_file_ref" not in message["files"][0]
    assert "/workspace/" not in str(payload)


def test_cross_owner_image_fails_without_changing_original(context):
    original = context.original(owner="other")
    with pytest.raises(HTTPException) as error:
        prepare(
            context,
            [
                {
                    "id": "a",
                    "role": "assistant",
                    "content": "![Image](/api/v1/files/image/content)",
                }
            ],
        )
    assert error.value.status_code == 404
    assert context.records["image"] is original


def test_uploaded_draft_receipt_is_private_until_committed_to_chat(context):
    original = context.original()
    original.meta["data"] = {"wangh_draft_attachment": True, "native_receipt_id": "pending"}
    message = {"role": "user", "files": [{"type": "image", "url": "/api/v1/files/image/content"}]}
    with pytest.raises(HTTPException) as error:
        prepare(context, [message])
    assert error.value.status_code == 404
    original.meta["data"]["chat_id"] = "chat"
    payload, _ = prepare(context, [message])
    assert next(iter(payload["history"]["messages"].values()))["files"][0]["type"] == "image"


def test_workspace_assets_copy_once_and_ignore_original_range(context):
    url = "/api/v1/dsh/chats/chat/_wangh/workspace/download?" + urlencode(
        {"path": context.session.context_state["workspace_root"] + "/report.txt"}
    )
    payload, metadata = prepare(
        context,
        [
            {
                "id": "a",
                "role": "assistant",
                "content": f"[Report]({url})\n[Again]({url})",
            }
        ],
    )
    assets = metadata["shared_snapshot"]["assets"]
    assert len(assets) == 1 and len(context.downloads) == 1
    asset = next(iter(assets.values()))
    record = context.records[asset["file_id"]]
    assert asset["owned_copy"] is True
    assert record.user_id == "shared-chat"
    assert record.data["chat_id"] == "share-id"
    assert "data" not in record.meta  # No premature ChatFile grant before share commit.
    assert context.downloads[0][0].headers.get("range") is None
    assert context.workspace["released"] is True
    context.workspace["chunks"] = [b"after edit"]
    from pathlib import Path

    assert Path(record.path).read_bytes() == b"before edit"
    assert "/workspace/" not in payload["history"]["messages"]["a"]["content"]


def test_later_missing_asset_rolls_back_only_owned_workspace_copies(context):
    original = context.original()
    url = "/api/v1/dsh/chats/chat/_wangh/workspace/download?path=report.txt"
    with pytest.raises(HTTPException):
        prepare(
            context,
            [
                {
                    "id": "a",
                    "role": "assistant",
                    "content": f"[Report]({url})\n![Missing](/api/v1/files/missing/content)",
                }
            ],
        )
    assert list(context.records) == ["image"]
    assert context.records["image"] is original
    assert context.workspace["released"] is True


@pytest.mark.parametrize("declared", [None, "5"])
def test_workspace_size_is_bounded_even_without_content_length(
    context, monkeypatch, declared
):
    monkeypatch.setattr(sharing, "MAX_UPLOAD_BYTES", 4)
    context.workspace["chunks"] = [b"12345"]
    if declared is not None:
        context.workspace["headers"]["content-length"] = declared
    with pytest.raises(HTTPException) as error:
        prepare(
            context,
            [
                {
                    "id": "a",
                    "role": "assistant",
                    "content": "[Report](/api/v1/dsh/chats/chat/_wangh/workspace/download?path=report.txt)",
                }
            ],
        )
    assert error.value.status_code == 413
    assert context.records == {}
    assert context.workspace["released"] is True


def test_snapshot_total_size_and_payload_size_are_bounded(context, monkeypatch):
    context.original(data=b"12345")
    monkeypatch.setattr(sharing, "MAX_SHARED_ASSET_BYTES", 4)
    with pytest.raises(HTTPException) as error:
        prepare(
            context,
            [
                {
                    "id": "a",
                    "role": "assistant",
                    "content": "![Image](/api/v1/files/image/content)",
                }
            ],
        )
    assert error.value.status_code == 413
    monkeypatch.setattr(sharing, "MAX_SHARED_PAYLOAD_BYTES", 10)
    with pytest.raises(HTTPException) as error:
        prepare(context, [{"id": "a", "role": "assistant", "content": "No files"}])
    assert error.value.status_code == 413


def test_external_urls_do_not_become_owner_assets_and_unsafe_item_urls_fail(context):
    url = "https://external.test/api/v1/files/image/content"
    payload, metadata = prepare(
        context, [{"id": "a", "role": "assistant", "content": f"![Image]({url})"}]
    )
    assert payload["history"]["messages"]["a"]["content"] == f"![Image]({url})"
    assert metadata["shared_snapshot"]["assets"] == {}
    with pytest.raises(HTTPException) as error:
        prepare(
            context,
            [
                {
                    "id": "a",
                    "role": "assistant",
                    "files": [{"type": "image", "url": "javascript:alert(1)"}],
                }
            ],
        )
    assert error.value.status_code == 400


def test_internal_asset_queries_cannot_add_redirects_or_other_chat_paths(context):
    for url in [
        "/api/v1/files/image/content?redirect=https://outside.test",
        "/api/v1/dsh/chats/other/_wangh/workspace/download?path=secret.txt",
    ]:
        with pytest.raises(HTTPException) as error:
            prepare(
                context, [{"id": "a", "role": "assistant", "content": f"[File]({url})"}]
            )
        assert error.value.status_code == 400
    assert not context.downloads


def test_cleanup_preserves_current_snapshot_and_original_uploads(context):
    original = context.original()
    _, metadata = prepare(
        context,
        [
            {
                "id": "a",
                "role": "assistant",
                "content": "[Report](/api/v1/dsh/chats/chat/_wangh/workspace/download?path=report.txt)\n![Image](/api/v1/files/image/content)",
            }
        ],
    )
    copied = next(
        asset
        for asset in metadata["shared_snapshot"]["assets"].values()
        if asset.get("owned_copy")
    )
    context.retained["current"] = SimpleNamespace(meta=metadata)
    asyncio.run(sharing.cleanup_shared_snapshot_assets(metadata))
    assert copied["file_id"] in context.records
    context.retained["current"] = None
    asyncio.run(sharing.cleanup_shared_snapshot_assets(metadata))
    assert list(context.records) == ["image"]
    assert context.records["image"] is original


def test_native_image_metadata_and_hash_are_verified(context, monkeypatch):
    data = b"native image bytes"
    attachment_id = "sha256:" + hashlib.sha256(data).hexdigest()

    async def rpc(chat, session, image_id):
        assert image_id == attachment_id
        return {
            "attachment": {"attachmentId": attachment_id, "mediaType": "image/png"},
            "data": base64.b64encode(data).decode(),
        }

    monkeypatch.setitem(
        sys.modules,
        "open_webui.routers.chats",
        SimpleNamespace(_conversation_attachment_data=rpc),
    )
    url = f"/api/v1/chats/chat/preview/attachments/{attachment_id}"
    payload, metadata = prepare(
        context, [{"id": "u", "role": "user", "files": [{"type": "image", "url": url}]}]
    )
    asset = next(iter(metadata["shared_snapshot"]["assets"].values()))
    assert asset["kind"] == "native_image" and asset["attachment_id"] == attachment_id
    assert asset["size"] == len(data)
    assert "/preview/" not in payload["history"]["messages"]["u"]["files"][0]["url"]

    async def changed(*args):
        return {
            "attachment": {"attachmentId": attachment_id, "mediaType": "image/png"},
            "data": base64.b64encode(b"changed").decode(),
        }

    monkeypatch.setitem(
        sys.modules,
        "open_webui.routers.chats",
        SimpleNamespace(_conversation_attachment_data=changed),
    )
    with pytest.raises(HTTPException) as error:
        prepare(
            context,
            [{"id": "u", "role": "user", "files": [{"type": "image", "url": url}]}],
        )
    assert error.value.status_code == 502


@pytest.mark.parametrize("content", [b"", b"copied with bounded reads"])
def test_local_snapshot_copy_is_private_streamed_and_preserves_empty_files(
    context, monkeypatch, tmp_path, content
):
    import io
    import stat
    from pathlib import Path

    class BoundedSource(io.BytesIO):
        def read(self, length=-1):
            assert length > 0
            return super().read(length)

    monkeypatch.setattr(sharing, "Storage", sharing.LocalStorageProvider())
    monkeypatch.setattr(sharing, "UPLOAD_DIR", str(tmp_path))
    asset = sharing._store_workspace_copy(
        BoundedSource(content),
        "chat",
        "share-id",
        "x" * 250,
        "text/plain",
        len(content),
    )
    record = context.records[asset["file_id"]]
    assert record.filename == "x" * 250
    assert Path(record.path).read_bytes() == content
    assert stat.S_IMODE(Path(record.path).stat().st_mode) == 0o600
