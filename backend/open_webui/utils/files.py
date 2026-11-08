from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    UploadFile,
)
from typing import Optional
from pathlib import Path

from open_webui.storage.provider import Storage

from open_webui.models.chats import Chats
from open_webui.models.files import Files
from open_webui.routers.files import upload_file_handler
from open_webui.utils.access_control.files import has_access_to_file
from open_webui.utils.chat_id import is_saved_chat_id
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES
import asyncio
import logging
import mimetypes
import base64
import ipaddress
import io
import re
import urllib.parse

import requests

log = logging.getLogger(__name__)

BASE64_IMAGE_URL_PREFIX = re.compile(r"data:image/\w+;base64,", re.IGNORECASE)
MARKDOWN_IMAGE_URL_PATTERN = re.compile(r"!\[(.*?)\]\((.+?)\)", re.IGNORECASE)
GENERATED_IMAGE_TEXT_MARKERS = (
    "successfully generated image",
    "generated image",
    "已生成图像",
)
LOCALHOST_NAMES = {"localhost", "localhost.localdomain"}


def validate_external_image_url(url: str):
    if any(ch in url for ch in ("\\", "\t", "\n", "\r")):
        raise ValueError("Invalid image URL")

    parsed_url = urllib.parse.urlparse(url)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.hostname:
        raise ValueError("Invalid image URL")

    hostname = parsed_url.hostname.strip("[]").lower()
    if hostname in LOCALHOST_NAMES or hostname.endswith(".localhost"):
        raise ValueError("Invalid image URL")

    try:
        if not ipaddress.ip_address(hostname).is_global:
            raise ValueError("Invalid image URL")
    except ValueError as e:
        if str(e) == "Invalid image URL":
            raise

    return True


def _download_external_image(url: str, headers=None):
    """Retry one interrupted download without regenerating or rebilling the image."""
    try:
        return _download_external_image_once(url, headers=headers)
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError):
        return _download_external_image_once(url, headers=headers)


def _download_external_image_once(url: str, headers=None):
    """Download at most the upload limit, allowing same-origin redirects and HTTPS upgrades."""
    request_headers = requests.structures.CaseInsensitiveDict(headers or {})
    request_headers["Accept-Encoding"] = "identity"
    for attempt in range(4):
        validate_external_image_url(url)
        response = requests.get(
            url, headers=request_headers, allow_redirects=False, timeout=30, stream=True
        )
        try:
            if response.is_redirect:
                target = urllib.parse.urljoin(url, response.headers["Location"])
                validate_external_image_url(target)
                source = urllib.parse.urlsplit(url)
                destination = urllib.parse.urlsplit(target)
                same_origin = (source.scheme, source.netloc) == (
                    destination.scheme, destination.netloc
                )
                https_upgrade = (
                    source.scheme == "http" and destination.scheme == "https"
                    and source.hostname == destination.hostname
                    and source.port in (None, 80) and destination.port in (None, 443)
                    and destination.username is None and destination.password is None
                )
                if not (same_origin or https_upgrade):
                    raise ValueError("Image redirect changed origin")
                if attempt == 3:
                    raise ValueError("Too many image redirects")
                url = target
                continue

            response.raise_for_status()
            if not 200 <= response.status_code < 300:
                raise ValueError("Image download returned no content")
            encodings = response.headers.get("Content-Encoding", "").split(",")
            if any(encoding.strip().lower() not in ("", "identity") for encoding in encodings):
                raise ValueError("Compressed image responses are not supported")
            declared_length = response.headers.get("Content-Length", "")
            if declared_length.isdecimal() and int(declared_length) > MAX_UPLOAD_BYTES:
                raise ValueError("Image download exceeds upload size limit")
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if not content_type.startswith("image/"):
                content_type = _guess_image_content_type(url)
            if not content_type:
                raise ValueError("URL does not point to an image")
            image_data = bytearray()
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if len(image_data) + len(chunk) > MAX_UPLOAD_BYTES:
                    raise ValueError("Image download exceeds upload size limit")
                image_data.extend(chunk)
            if not image_data:
                raise ValueError("Image download returned no content")
            return bytes(image_data), content_type
        finally:
            response.close()


def get_image_data(data: str, headers=None):
    try:
        if data.startswith("http://") or data.startswith("https://"):
            return _download_external_image(data, headers=headers)
        else:
            if "," in data:
                header, encoded = data.split(",", 1)
                mime_type = header.split(";")[0].lstrip("data:")
                img_data = base64.b64decode(encoded)
            else:
                mime_type = "image/png"
                img_data = base64.b64decode(data)
            return img_data, mime_type
    except Exception as e:
        log.exception(f"Error loading image data: {e}")
        return None, None


def upload_image(request, image_data, content_type, metadata, user, db=None):
    image_format = mimetypes.guess_extension(content_type)
    file = UploadFile(
        file=io.BytesIO(image_data),
        filename=f"generated-image{image_format}",
        headers={
            "content-type": content_type,
        },
    )
    file_item = upload_file_handler(
        request,
        file=file,
        metadata=metadata,
        process=False,
        user=user,
        db=db,
    )

    if file_item and file_item.id:
        chat_id = metadata.get("chat_id")
        message_id = metadata.get("message_id")

        if is_saved_chat_id(chat_id) and message_id:
            Chats.insert_chat_files(
                chat_id=chat_id,
                message_id=message_id,
                file_ids=[file_item.id],
                user_id=user.id,
                db=db,
            )

    if getattr(request.state, "image_workspace_target", None) is not None:
        request.state.generated_image_files.append(
            (file_item, image_data, content_type)
        )

    url = request.app.url_path_for("get_file_content_by_id", id=file_item.id)
    return file_item, url


def get_conversation_workspace_target(metadata, user):
    from open_webui.models.folders import Folders, folder_workspace_bindings
    from open_webui.routers.agent_files import WorkspaceScope, _workspace_scope
    from open_webui.utils.agent_workspace import conversation_workspace_path

    chat_id = metadata.get("chat_id")
    if not chat_id or str(chat_id).startswith("channel:"):
        return None

    user_id = str(user.id)
    project_id = metadata.get("project_id")
    folder_id = (
        Chats.get_chat_folder_id(chat_id, user_id)
        if is_saved_chat_id(chat_id)
        else None
    )
    if folder_id:
        folders = Folders.get_folders_by_user_id(user_id)
        binding = folder_workspace_bindings(folders)[folder_id]
        root = binding.root
        project_id = binding.project_id
    else:
        root = conversation_workspace_path(project_id, user_id, chat_id)

    scope = (
        _workspace_scope(user, project_id)
        if project_id is not None
        else WorkspaceScope(user_id, None, None, root)
    )
    return scope, scope.relative_path(root)


async def save_generated_images_to_workspace(request, user):
    from open_webui.routers.agent_files import upload_to_workspace

    pending = getattr(request.state, "generated_image_files", [])
    if not pending:
        return
    request.state.generated_image_files = []
    workspace, directory = request.state.image_workspace_target
    for file_item, image_data, content_type in pending:
        try:
            multipart = requests.Request(
                "POST",
                str(request.url),
                files={
                    "file": (
                        f"{file_item.id}_{file_item.filename}",
                        image_data,
                        content_type,
                    )
                },
            ).prepare()
            scope = dict(request.scope)
            scope["method"] = "POST"
            scope["headers"] = [
                (key, value)
                for key, value in scope.get("headers", [])
                if key.lower() not in {b"content-type", b"content-length"}
            ] + [
                (name.lower().encode("ascii"), multipart.headers[name].encode("ascii"))
                for name in ("Content-Type", "Content-Length")
            ]
            body = multipart.body

            async def receive():
                nonlocal body
                chunk, body = body, b""
                return {"type": "http.request", "body": chunk, "more_body": False}

            uploaded = await upload_to_workspace(
                Request(scope, receive=receive), user, directory, workspace
            )
            await asyncio.to_thread(
                Files.update_file_metadata_by_id,
                file_item.id,
                {
                    "workspace": {
                        "root": workspace.root,
                        "path": uploaded["path"],
                        "project_id": workspace.project_id,
                    }
                },
            )
        except Exception:
            # The native file remains downloadable if the workspace is unavailable.
            log.warning(
                "Could not copy generated image %s to workspace",
                file_item.id,
                exc_info=True,
            )


def get_image_base64_from_url(url: str, user=None) -> Optional[str]:
    try:
        if url.startswith("http"):
            image_data, content_type = _download_external_image(url)
            encoded_string = base64.b64encode(image_data).decode("utf-8")
            return f"data:{content_type};base64,{encoded_string}"
        else:
            path = urllib.parse.urlsplit(url).path
            local_url = re.fullmatch(r"/api/v1/files/([^/]+)/content/?", path)
            file_id = urllib.parse.unquote(local_url.group(1)) if local_url else url
            file = Files.get_file_by_id(file_id)

            if not file:
                return None
            if user is not None and not (
                file.user_id == user.id
                or user.role == "admin"
                or has_access_to_file(file_id, "read", user)
            ):
                return None

            file_path = Storage.get_file(file.path)
            file_path = Path(file_path)

            if file_path.is_file():
                with open(file_path, "rb") as image_file:
                    encoded_string = base64.b64encode(image_file.read()).decode("utf-8")
                    content_type = (file.meta or {}).get(
                        "content_type"
                    ) or mimetypes.guess_type(file_path.name)[0]
                    return f"data:{content_type};base64,{encoded_string}"
            else:
                return None

    except Exception as e:
        return None


def get_image_url_from_base64(request, base64_image_string, metadata, user):
    if BASE64_IMAGE_URL_PREFIX.match(base64_image_string):
        image_url = ""
        image_data, content_type = get_image_data(base64_image_string)
        if image_data is not None:
            _, image_url = upload_image(
                request,
                image_data,
                content_type,
                metadata,
                user,
            )

        return image_url
    return None


def convert_markdown_base64_images(request, content: str, metadata, user):
    def replace(match):
        base64_string = match.group(2)
        url = get_image_url_from_base64(request, base64_string, metadata, user)
        if url:
            return f"![{match.group(1)}]({url})"
        return match.group(0)

    return MARKDOWN_IMAGE_URL_PATTERN.sub(replace, content)


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".tiff", ".ico"}


def _guess_image_content_type(url: str) -> Optional[str]:
    from urllib.parse import urlparse
    ext = Path(urlparse(url).path).suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return mimetypes.types_map.get(ext, "image/png")
    return None


def normalize_generated_image_text(content: str) -> str:
    """Recognize image-only provider replies before the shared file conversion.

    Called only for image generation results, never for ordinary chat links.
    Existing Markdown images and surrounding prose retain their original form.
    """
    existing_images = {match.group(2) for match in MARKDOWN_IMAGE_URL_PATTERN.finditer(content)}

    def replace(match):
        line = match.group(0).strip()
        link = re.fullmatch(r"\[([^\]\n]*)\]\(([^\s]+)\)", line)
        url = link.group(2) if link else line.removeprefix("<").removesuffix(">")
        if not re.fullmatch(r"(?:https?://[^\s<>]+|data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]+)", url):
            return match.group(0)
        if url in existing_images or (not url.startswith("data:image/") and not _guess_image_content_type(url)):
            return match.group(0)
        # Escaped parentheses retain the URL without closing the Markdown image early.
        url = url.replace("(", "%28").replace(")", "%29")
        return f"![Generated Image]({url})"

    return re.sub(r"^[^\n]+$", replace, content, flags=re.MULTILINE)


def _image_download_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    query = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if key != "attachment"
    ]
    query.append(("attachment", "true"))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def _rewrite_localized_image_downloads(content: str, urls: dict) -> str:
    """Keep provider download links on the same durable file as their image."""
    def replace(match):
        url = match.group(2)
        parts = urllib.parse.urlsplit(url)
        normalized = urllib.parse.urlunsplit(
            parts._replace(path=parts.path.replace("/cdn/download/", "/cdn/"))
        )
        local_url = urls.get(url) or urls.get(normalized)
        return f"[{match.group(1)}]({_image_download_url(local_url)})" if local_url else match.group(0)

    return re.sub(r"(?<!!)\[([^\]\n]*)\]\(([^)\s]+)\)", replace, content)


def convert_markdown_external_images_to_local(
    request, content: str, metadata, user
):
    url_cache = {}

    def replace(match):
        alt_text = match.group(1)
        url = match.group(2)

        if not url.startswith("http://") and not url.startswith("https://"):
            return match.group(0)
        if "/api/v1/files/" in url:
            return match.group(0)

        if url in url_cache:
            local_url = url_cache[url]
            if local_url is None:
                return match.group(0)
            return f"![{alt_text}]({local_url})"

        # Reuse cached result for download variant (cdn/download/path → cdn/path)
        normalized = url.replace("/cdn/download/", "/cdn/")
        if normalized != url and normalized in url_cache:
            local_url = url_cache[normalized]
            if local_url is None:
                return match.group(0)
            url_cache[url] = local_url
            return f"![{alt_text}]({local_url})"

        try:
            image_data, content_type = _download_external_image(url)
            _, local_url = upload_image(
                request, image_data, content_type, metadata, user
            )
            url_cache[url] = local_url
            log.info(
                f"Localized external image: {url[:80]}... -> {local_url}"
            )
            return f"![{alt_text}]({local_url})"

        except Exception as e:
            log.warning(f"Failed to localize external image {url[:100]}: {e}")
            url_cache[url] = None
            return match.group(0)

    content = MARKDOWN_IMAGE_URL_PATTERN.sub(replace, content)
    return _rewrite_localized_image_downloads(content, url_cache)


def looks_like_generated_image_markdown(content: str) -> bool:
    if not content:
        return False

    image_matches = list(MARKDOWN_IMAGE_URL_PATTERN.finditer(content))
    if not image_matches:
        return False

    normalized = content.strip().lower()
    if any(marker in normalized for marker in GENERATED_IMAGE_TEXT_MARKERS):
        return True

    content_without_images = MARKDOWN_IMAGE_URL_PATTERN.sub("", content).strip()
    return not content_without_images


def convert_markdown_generated_images_to_local(
    request, content: str, metadata, user
):
    if not looks_like_generated_image_markdown(content):
        return content

    url_cache = {}

    def replace(match):
        alt_text = match.group(1)
        url = match.group(2)

        if not url.startswith("http://") and not url.startswith("https://"):
            return match.group(0)
        if "/api/v1/files/" in url:
            return match.group(0)

        if url in url_cache:
            local_url = url_cache[url]
            return f"![{alt_text}]({local_url})" if local_url else match.group(0)

        try:
            image_data, content_type = get_image_data(url)
            if image_data is None or not content_type:
                url_cache[url] = None
                return match.group(0)

            _, local_url = upload_image(
                request, image_data, content_type, metadata, user
            )
            url_cache[url] = local_url
            log.info(f"Localized generated image: {url[:80]}... -> {local_url}")
            return f"![{alt_text}]({local_url})"
        except Exception as e:
            log.warning(f"Failed to localize generated image {url[:100]}: {e}")
            url_cache[url] = None
            return match.group(0)

    content = MARKDOWN_IMAGE_URL_PATTERN.sub(replace, content)
    return _rewrite_localized_image_downloads(content, url_cache)


_LOCAL_IMAGE_RE = re.compile(
    r"(!\[.*?\]\((/api/v1/files/[^)]+)\))",
    re.MULTILINE,
)


def ensure_image_download_links(content: str) -> str:
    """Append a native download target; the conversation localizes its label."""
    def _add_link(match):
        full = match.group(1)
        url = match.group(2)
        download_url = _image_download_url(url)
        if f"]({download_url})" in content:
            return full
        return f"{full}\n\n[Download]({download_url})"
    return _LOCAL_IMAGE_RE.sub(_add_link, content)


def load_b64_audio_data(b64_str):
    try:
        if "," in b64_str:
            header, b64_data = b64_str.split(",", 1)
        else:
            b64_data = b64_str
            header = "data:audio/wav;base64"
        audio_data = base64.b64decode(b64_data)
        content_type = (
            header.split(";")[0].split(":")[1] if ";" in header else "audio/wav"
        )
        return audio_data, content_type
    except Exception as e:
        print(f"Error decoding base64 audio data: {e}")
        return None, None


def upload_audio(request, audio_data, content_type, metadata, user):
    audio_format = mimetypes.guess_extension(content_type)
    file = UploadFile(
        file=io.BytesIO(audio_data),
        filename=f"generated-{audio_format}",
        headers={
            "content-type": content_type,
        },
    )
    file_item = upload_file_handler(
        request,
        file=file,
        metadata=metadata,
        process=False,
        user=user,
    )
    url = request.app.url_path_for("get_file_content_by_id", id=file_item.id)
    return url


def get_audio_url_from_base64(request, base64_audio_string, metadata, user):
    if "data:audio/wav;base64" in base64_audio_string:
        audio_url = ""
        audio_data, content_type = load_b64_audio_data(base64_audio_string)
        if audio_data is not None:
            audio_url = upload_audio(
                request,
                audio_data,
                content_type,
                metadata,
                user,
            )
        return audio_url
    return None


def get_file_url_from_base64(request, base64_file_string, metadata, user):
    if "data:image/png;base64" in base64_file_string:
        return get_image_url_from_base64(request, base64_file_string, metadata, user)
    elif "data:audio/wav;base64" in base64_file_string:
        return get_audio_url_from_base64(request, base64_file_string, metadata, user)
    return None


def get_image_base64_from_file_id(id: str) -> Optional[str]:
    file = Files.get_file_by_id(id)
    if not file:
        return None

    try:
        file_path = Storage.get_file(file.path)
        file_path = Path(file_path)

        if file_path.is_file():
            with open(file_path, "rb") as image_file:
                encoded_string = base64.b64encode(image_file.read()).decode("utf-8")
                content_type, _ = mimetypes.guess_type(file_path.name)
                return f"data:{content_type};base64,{encoded_string}"
        else:
            return None
    except Exception as e:
        return None
