import base64
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route

from open_webui.models.folders import Folders
from open_webui.routers import agent_files
from open_webui.utils import files, middleware
from open_webui.utils.agent_workspace import (
    conversation_workspace_path,
    project_workspace_path,
)


def _user():
    return SimpleNamespace(id="user-a", role="user")


def _request():
    app = Starlette(
        routes=[
            Route(
                "/api/v1/files/{id}/content",
                lambda request: None,
                name="get_file_content_by_id",
            )
        ]
    )
    return Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "http",
            "server": ("testserver", 80),
            "path": "/api/chat/completions",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
            "app": app,
        }
    )


def _image_response(status, content=b"", headers=None):
    response = files.requests.Response()
    response.status_code = status
    response._content = content
    response._content_consumed = True
    response.headers.update(headers or {})
    return response


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_generated_image_saves_original_bytes_after_https_redirect(monkeypatch, status):
    url = "http://images.provider.test/generated.png"
    secure = url.replace("http://", "https://", 1)
    original = b"\x89PNG\r\n\x1a\noriginal-image"
    get = Mock(side_effect=[
        _image_response(status, headers={"Location": secure}),
        _image_response(200, original, {"Content-Type": "image/png"}),
    ])
    upload = Mock(return_value=(SimpleNamespace(id="saved"), "/api/v1/files/saved/content"))
    monkeypatch.setattr(files.requests, "get", get)
    monkeypatch.setattr(files, "upload_image", upload)

    result = files.convert_markdown_generated_images_to_local(
        _request(), f"![Generated Image]({url})", {}, _user()
    )

    assert result == "![Generated Image](/api/v1/files/saved/content)"
    assert [call.args[0] for call in get.call_args_list] == [url, secure]
    assert upload.call_args.args[1:3] == (original, "image/png")


def test_image_reference_follows_relative_same_origin_redirect(monkeypatch):
    get = Mock(side_effect=[
        _image_response(302, headers={"Location": "/download/result.png"}),
        _image_response(200, b"original", {"Content-Type": "image/png"}),
    ])
    monkeypatch.setattr(files.requests, "get", get)
    assert files.get_image_base64_from_url("https://images.provider.test/image") == (
        "data:image/png;base64," + base64.b64encode(b"original").decode()
    )
    assert get.call_args.args[0] == "https://images.provider.test/download/result.png"


@pytest.mark.parametrize("target", [
    "http://127.0.0.1/private.png", "http://169.254.169.254/private.png",
    "http://localhost/private.png", "https://other.provider.test/private.png",
    "http://images.provider.test/downgrade.png",
])
def test_image_redirect_does_not_escape_the_original_server(monkeypatch, target):
    get = Mock(return_value=_image_response(302, headers={"Location": target}))
    monkeypatch.setattr(files.requests, "get", get)
    assert files.get_image_data("https://images.provider.test/image.png") == (None, None)
    get.assert_called_once()


def test_image_redirect_loop_is_bounded(monkeypatch):
    get = Mock(side_effect=lambda *args, **kwargs: _image_response(308, headers={"Location": "/loop.png"}))
    monkeypatch.setattr(files.requests, "get", get)
    assert files.get_image_data("https://images.provider.test/loop.png") == (None, None)
    assert get.call_count == 4


def test_generated_image_retries_interrupted_download_and_saves_only_complete_bytes(monkeypatch):
    interrupted = _image_response(200, headers={"Content-Type": "image/png"})

    def chunks(**_kwargs):
        yield b"partial-image"
        raise files.requests.exceptions.ChunkedEncodingError("connection closed")

    interrupted.iter_content = chunks
    interrupted.close = Mock()
    original = b"complete-image"
    complete = _image_response(200, original, {"Content-Type": "image/png"})
    complete.close = Mock()
    get = Mock(side_effect=[interrupted, complete])
    upload = Mock(return_value=(SimpleNamespace(id="saved"), "/api/v1/files/saved/content"))
    monkeypatch.setattr(files.requests, "get", get)
    monkeypatch.setattr(files, "upload_image", upload)
    url = "https://images.provider.test/result.png"

    assert files.convert_markdown_generated_images_to_local(
        _request(), f"![Generated Image]({url})", {}, _user()
    ) == "![Generated Image](/api/v1/files/saved/content)"
    assert [call.args[0] for call in get.call_args_list] == [url, url]
    interrupted.close.assert_called_once()
    complete.close.assert_called_once()
    upload.assert_called_once()
    assert upload.call_args.args[1:3] == (original, "image/png")


@pytest.mark.parametrize("error", [
    files.requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING"),
    files.requests.exceptions.Timeout("timed out"),
])
def test_image_connection_retries_are_bounded(monkeypatch, error):
    get = Mock(side_effect=error)
    monkeypatch.setattr(files.requests, "get", get)
    assert files.get_image_data("https://images.provider.test/result.png") == (None, None)
    assert get.call_count == 2


def test_image_permission_denial_is_not_retried(monkeypatch):
    response = _image_response(403)
    get = Mock(return_value=response)
    monkeypatch.setattr(files.requests, "get", get)
    assert files.get_image_data("https://images.provider.test/result.png") == (None, None)
    get.assert_called_once()


@pytest.mark.parametrize("encoding", ["gzip", "BR", "identity, gzip"])
def test_remote_image_rejects_compressed_response_before_reading(monkeypatch, encoding):
    response = _image_response(200, headers={
        "Content-Type": "image/png", "Content-Encoding": encoding,
    })
    response.iter_content = Mock(side_effect=AssertionError("response body was read"))
    get = Mock(return_value=response)
    monkeypatch.setattr(files.requests, "get", get)

    with pytest.raises(ValueError, match="Compressed image"):
        files._download_external_image(
            "https://images.provider.test/image.png",
            headers={"Authorization": "Bearer image-token", "accept-encoding": "gzip"},
        )

    response.iter_content.assert_not_called()
    assert get.call_args.kwargs["stream"] is True
    assert get.call_args.kwargs["headers"]["Accept-Encoding"] == "identity"
    assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer image-token"


def test_remote_image_rejects_declared_oversize_before_reading(monkeypatch):
    response = _image_response(200, headers={
        "Content-Type": "image/png", "Content-Length": str(files.MAX_UPLOAD_BYTES + 1),
    })
    response.iter_content = Mock(side_effect=AssertionError("response body was read"))
    monkeypatch.setattr(files.requests, "get", Mock(return_value=response))

    with pytest.raises(ValueError, match="upload size limit"):
        files._download_external_image("https://images.provider.test/image.png")
    response.iter_content.assert_not_called()


def test_remote_image_enforces_limit_while_streaming(monkeypatch):
    response = _image_response(200, headers={"Content-Type": "image/png"})
    response.iter_content = Mock(return_value=iter([b"abc", b"de"]))
    monkeypatch.setattr(files.requests, "get", Mock(return_value=response))
    monkeypatch.setattr(files, "MAX_UPLOAD_BYTES", 4)

    with pytest.raises(ValueError, match="upload size limit"):
        files._download_external_image("https://images.provider.test/image.png")
    response.iter_content.assert_called_once_with(chunk_size=64 * 1024)


@pytest.mark.parametrize("status", [200, 204, 304])
def test_empty_image_download_is_never_uploaded(monkeypatch, status):
    monkeypatch.setattr(files.requests, "get", Mock(return_value=_image_response(status)))
    upload = Mock()
    monkeypatch.setattr(files, "upload_image", upload)
    content = "![Generated Image](https://images.provider.test/image.png)"
    assert files.convert_markdown_generated_images_to_local(_request(), content, {}, _user()) == content
    upload.assert_not_called()


@pytest.mark.asyncio
async def test_payload_trims_history_before_loading_images(monkeypatch):
    loaded = []

    def load_image(url, user):
        loaded.append(url)
        assert user.id == "user-a"
        return f"data:image/png;base64,{url}"

    monkeypatch.setattr(middleware, "is_agent_image_model", lambda model: True)
    monkeypatch.setattr(
        middleware, "apply_params_to_form_data", lambda data, model: data
    )
    monkeypatch.setattr(
        middleware,
        "apply_system_prompt_to_body",
        lambda system, data, *args, **kwargs: data,
    )
    monkeypatch.setattr(middleware, "get_conversation_workspace_target", lambda *args: None)
    monkeypatch.setattr(middleware, "get_image_base64_from_url", load_image)
    monkeypatch.setattr(
        middleware,
        "verify_and_trim_messages",
        lambda *args, **kwargs: {
            "truncated": False,
            "max_context": 256000,
            "recommended_context": 220000,
            "estimated_tokens": 100,
        },
    )
    previous = "/api/v1/files/previous/content"
    form_data = {
        "model": "image-model",
        "messages": [
            {"role": "system", "content": "Draw clearly."},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "discarded-user-image"}},
                ],
            },
            {"role": "assistant", "content": "![old](discarded-output-image)"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Draw a building."},
                    {"type": "image_url", "image_url": {"url": "previous-input"}},
                ],
            },
            {
                "role": "assistant",
                "content": f"![first](/api/v1/files/first/content)\n![last]({previous})",
            },
            {"role": "assistant", "content": "Use the previous result."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Change the background."},
                    {"type": "text", "text": "Keep the lettering."},
                    {
                        "type": "image_url",
                        "image_url": {"url": "reference", "detail": "high"},
                    },
                    {"type": "image_url", "image_url": {"url": "reference"}},
                ],
            },
        ],
    }

    payload, _, _ = await middleware.process_chat_payload(
        _request(), form_data, _user(), {}, {}
    )

    assert sorted(loaded) == sorted(["previous-input", "/api/v1/files/first/content", previous, "reference"])
    assert [message["role"] for message in payload["messages"]] == ["user", "assistant", "assistant", "user"]
    assert payload["messages"][2]["content"] == [{"type": "text", "text": "Use the previous result."}]
    content = payload["messages"][-1]["content"]
    assert [part["text"] for part in content if part["type"] == "text"] == [
        "Change the background.",
        "Keep the lettering.",
    ]
    assert content[2]["image_url"]["detail"] == "high"


def test_structured_previous_output_preserves_all_reference_images():
    previous = {"type": "image_url", "image_url": {"url": "latest", "detail": "low"}}
    messages = [
        {
            "role": "assistant",
            "content": [
                {"type": "image_url", "image_url": {"url": "older"}},
                previous,
            ],
        },
        {"role": "user", "content": "Make it brighter."},
    ]
    result = middleware.trim_image_model_messages(messages)
    assert result == [
        messages[0],
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Make it brighter."},
            ],
        }
    ]


def test_image_context_keeps_only_the_previous_turn_and_is_idempotent():
    messages = [
        {"role": "system", "content": "Do not forward this system prompt."},
        {"role": "user", "content": "Discard this old request."},
        {"role": "assistant", "content": "![Old](expired-image)"},
        {"role": "user", "content": "Draw a red house."},
        {"role": "tool", "content": "Do not forward tool output."},
        {"role": "assistant", "content": "A house at sunset. ![Image](recent-image)"},
        {"role": "user", "content": "Make it blue."},
    ]
    result = middleware.trim_image_model_messages(messages)
    assert result == [
        {"role": "user", "content": [{"type": "text", "text": "Draw a red house."}]},
        {"role": "assistant", "content": [
            {"type": "text", "text": "A house at sunset."},
            {"type": "image_url", "image_url": {"url": "recent-image"}},
        ]},
        {"role": "user", "content": [{"type": "text", "text": "Make it blue."}]},
    ]
    assert middleware.trim_image_model_messages(result) == result


def test_native_image_url_uses_file_identity_and_owner(monkeypatch, tmp_path):
    image = tmp_path / "image.png"
    image.write_bytes(b"image-data")
    record = SimpleNamespace(
        user_id="user-a", path=str(image), meta={"content_type": "image/png"}
    )
    lookup = Mock(return_value=record)
    read = Mock(return_value=str(image))
    monkeypatch.setattr(files.Files, "get_file_by_id", lookup)
    monkeypatch.setattr(files.Storage, "get_file", read)
    monkeypatch.setattr(files, "has_access_to_file", lambda *args: False)

    result = files.get_image_base64_from_url(
        "/api/v1/files/image-id/content?attachment=true", _user()
    )
    assert result == "data:image/png;base64," + base64.b64encode(b"image-data").decode()
    lookup.assert_called_once_with("image-id")

    record.user_id = "user-b"
    read.reset_mock()
    assert (
        files.get_image_base64_from_url("/api/v1/files/image-id/content", _user())
        is None
    )
    read.assert_not_called()


def test_image_download_target_preserves_native_file_url_and_existing_query():
    content = "![Image](/api/v1/files/image-a/content?version=2&attachment=false)"
    result = files.ensure_image_download_links(content)
    assert result.startswith(content)
    assert "[Download](/api/v1/files/image-a/content?version=2&attachment=true)" in result
    assert files.ensure_image_download_links(result) == result


@pytest.mark.parametrize("download_path", ["/cdn/image.png", "/cdn/download/image.png"])
def test_generated_image_and_provider_download_share_the_saved_file(monkeypatch, download_path):
    monkeypatch.setattr(files, "get_image_data", Mock(return_value=(b"image", "image/png")))
    upload = Mock(return_value=(SimpleNamespace(id="image-a"), "/api/v1/files/image-a/content"))
    monkeypatch.setattr(files, "upload_image", upload)
    content = (
        "Generated image\n\n![Image](https://provider.test/cdn/image.png)\n\n"
        f"[Download](https://provider.test{download_path})"
    )

    result = files.convert_markdown_generated_images_to_local(_request(), content, {}, _user())
    result = files.ensure_image_download_links(result)

    assert "https://provider.test" not in result
    assert result.count("[Download](/api/v1/files/image-a/content?attachment=true)") == 1
    upload.assert_called_once()


def test_unrelated_link_does_not_hide_the_image_download():
    content = "![Image](/api/v1/files/image-a/content)\n\n[Source](https://reference.test)"
    result = files.ensure_image_download_links(content)
    assert "[Download](/api/v1/files/image-a/content?attachment=true)" in result
    assert "[Source](https://reference.test)" in result
    assert files.ensure_image_download_links(result) == result


def test_selected_subdirectory_is_preserved_for_generated_images(monkeypatch):
    root = project_workspace_path(7)
    folder = SimpleNamespace(
        id="src",
        name="src",
        parent_id=None,
        meta={
            "workspace_project_id": 7,
            "workspace_root": f"{root}/src",
        },
    )
    folder_lookup = Mock(return_value="src")
    monkeypatch.setattr(files.Chats, "get_chat_folder_id", folder_lookup)
    monkeypatch.setattr(Folders, "get_folders_by_user_id", lambda user_id: [folder])
    scope = agent_files.WorkspaceScope("user-a", 7, None, root)
    project_lookup = Mock(return_value=scope)
    monkeypatch.setattr(agent_files, "_workspace_scope", project_lookup)
    user = _user()

    assert files.get_conversation_workspace_target({"chat_id": "chat-a"}, user) == (
        scope,
        "src",
    )
    folder_lookup.assert_called_once_with("chat-a", "user-a")
    project_lookup.assert_called_once_with(user, 7)


def test_unselected_workspace_uses_a_private_conversation_directory(monkeypatch):
    monkeypatch.setattr(files.Chats, "get_chat_folder_id", lambda *args: None)
    first, directory = files.get_conversation_workspace_target({"chat_id": "chat-a"}, _user())
    second, _ = files.get_conversation_workspace_target({"chat_id": "chat-b"}, _user())
    assert first.root == conversation_workspace_path(None, "user-a", "chat-a")
    assert first.root != second.root
    assert directory == "."
    assert first.metered is False


@pytest.mark.asyncio
@pytest.mark.parametrize("unavailable", [False, True])
async def test_generated_image_keeps_native_identity_and_copies_original_bytes(
    monkeypatch, unavailable
):
    request = _request()
    workspace = agent_files.WorkspaceScope("user-a", 7, None, project_workspace_path(7))
    request.state.image_workspace_target = (workspace, "src")
    request.state.generated_image_files = []
    image = SimpleNamespace(id="generated-id", filename="generated-image.png")
    native_upload = Mock(return_value=image)
    association = Mock()
    update = Mock()
    uploads = []
    monkeypatch.setattr(files, "upload_file_handler", native_upload)
    monkeypatch.setattr(files.Chats, "insert_chat_files", association)
    monkeypatch.setattr(files.Files, "update_file_metadata_by_id", update)

    async def upload(request, user, directory, scope):
        assert user.id == "user-a"
        assert scope is workspace
        assert directory == "src"
        async with request.form() as form:
            file = form["file"]
            uploads.append((file.filename, await file.read(), file.content_type))
        if unavailable:
            raise HTTPException(status_code=503, detail="Workspace unavailable")
        return {"path": "src/generated-id_generated-image.png"}

    monkeypatch.setattr(agent_files, "upload_to_workspace", upload)
    metadata = {"chat_id": "chat-a", "message_id": "message-a"}
    record, url = files.upload_image(
        request, b"original-image", "image/png", metadata, _user()
    )
    assert record is image
    assert url == "/api/v1/files/generated-id/content"
    association.assert_called_once_with(
        chat_id="chat-a",
        message_id="message-a",
        file_ids=["generated-id"],
        user_id="user-a",
        db=None,
    )

    await files.save_generated_images_to_workspace(request, _user())
    await files.save_generated_images_to_workspace(request, _user())
    assert uploads == [
        ("generated-id_generated-image.png", b"original-image", "image/png")
    ]
    assert request.state.generated_image_files == []
    if unavailable:
        update.assert_not_called()
    else:
        update.assert_called_once_with(
            "generated-id",
            {
                "workspace": {
                    "root": workspace.root,
                    "path": "src/generated-id_generated-image.png",
                    "project_id": 7,
                }
            },
        )
