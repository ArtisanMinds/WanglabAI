"""Fixed-origin Docs resource relay, adapted from the existing DSH Browser relay.

The editor authenticates document access with its signed config. This public
asset transport never passes WebUI cookies, login tokens or arbitrary targets.
"""

from __future__ import annotations

import asyncio
import os
import re
from contextlib import suppress
from urllib.parse import quote, unquote, urlsplit

import aiohttp
from fastapi import APIRouter, HTTPException, Request, WebSocket
from fastapi.responses import Response, StreamingResponse

router = APIRouter(prefix="/onlyoffice", include_in_schema=False)
_VERSION = re.compile(r"^\d+\.\d+\.\d+[.\-][\w]+/")
_ASSETS = {"web-apps", "sdkjs", "sdkjs-plugins", "fonts", "dictionaries"}


def _allowed(path: str, *, websocket: bool = False, method: str = "GET") -> bool:
    decoded = unquote(path)
    if any(part in {".", ".."} for part in decoded.split("/")) or "\\" in decoded or "\x00" in decoded:
        return False
    plain = _VERSION.sub("", decoded)
    # SockJS uses both HTTP polling and WebSocket beneath this document key.
    if re.fullmatch(r"doc/[A-Za-z0-9_.=-]{1,256}/c(?:/[A-Za-z0-9_./-]*)?", plain):
        return method in {"GET", "HEAD", "POST", "OPTIONS"}
    # The standard Download As action posts its signed payload to this document key.
    if re.fullmatch(r"downloadas/[A-Za-z0-9_.=-]{1,256}", plain):
        return not websocket and method == "POST"
    if websocket or method not in {"GET", "HEAD"}:
        return False
    return (plain.split("/", 1)[0] in _ASSETS and "/" in plain
            or plain in {"document_editor_service_worker.js", "plugins.json", "themes.json"}
            or re.fullmatch(r"cache/files/[A-Za-z0-9_./%=+@~-]+", plain) is not None)


def _base() -> str:
    base = os.environ.get("ONLYOFFICE_DOCUMENT_SERVER_URL", "").rstrip("/")
    parsed = urlsplit(base)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise HTTPException(503, "ONLYOFFICE Docs is not configured")
    return base


def editor_origin(request) -> str:
    """Recover the browser origin when a reverse proxy removed Host's port.

    Browser Origin/Referer may supply the port only for the same hostname.
    Forwarded-host is not an authority and an HTTPS request cannot downgrade.
    The result is used for editor URLs, never to select the upstream service.
    """
    scheme = "https" if request.url.scheme in {"https", "wss"} else "http"
    current = urlsplit(f"{scheme}://{request.url.netloc}")
    for header in ("origin", "referer"):
        raw = request.headers.get(header, "")
        try:
            candidate = urlsplit(raw)
            if (candidate.scheme not in {"http", "https"} or not candidate.hostname
                    or candidate.hostname.lower() != (current.hostname or "").lower()
                    or candidate.username or candidate.password
                    or candidate.fragment or candidate.port is not None and not 1 <= candidate.port <= 65535
                    or scheme == "https" and candidate.scheme != "https"
                    or header == "origin" and (candidate.path not in {"", "/"} or candidate.query)):
                continue
        except ValueError:
            continue
        return f"{candidate.scheme}://{candidate.netloc}"
    return f"{scheme}://{request.url.netloc}"


def _headers(request) -> dict[str, str]:
    # Match the DS nginx reverse-proxy contract, including the subpath used by
    # redirects and editor-created socket/resource URLs. Never copy identity.
    headers = {key: value for key, value in request.headers.items() if key.lower() in {
        "accept", "accept-language", "content-type", "range", "if-range",
        "if-none-match", "if-modified-since", "cache-control",
    }}
    public = urlsplit(editor_origin(request))
    headers.update({"Accept-Encoding": "identity", "X-Forwarded-Host": public.netloc,
                    "X-Forwarded-Proto": public.scheme,
                    "X-Forwarded-Prefix": "/onlyoffice"})
    return headers


def _url(path: str, query: str) -> str:
    return _base() + "/" + quote(path, safe="/%:@!$&'()*+,;=-._~") + ("?" + query if query else "")


async def _session():
    from open_webui.routers.dsh_web import _get_proxy_session
    return await _get_proxy_session()


@router.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "OPTIONS"])
async def resource(request: Request, path: str) -> Response:
    if not _allowed(path, method=request.method):
        raise HTTPException(404, "Editor resource not found")
    session = await _session()
    headers = _headers(request)
    if request.method in {"GET", "HEAD"}:
        headers["Accept-Encoding"] = request.headers.get("accept-encoding", "identity")
    try:
        upstream = await session.request(request.method, _url(path, str(request.query_params)),
            headers=headers, data=request.stream() if request.method == "POST" else None,
            allow_redirects=False, auto_decompress=False)
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise HTTPException(503, "Document editor is temporarily unavailable") from error
    from open_webui.routers.dsh_web import _response_headers
    output = _response_headers(upstream.headers)
    # A DS redirect may only return to this relay's permitted resource paths.
    if location := upstream.headers.get("location"):
        parsed = urlsplit(location)
        target = parsed.path.removeprefix("/onlyoffice/").lstrip("/")
        if (parsed.netloc and parsed.netloc not in {urlsplit(editor_origin(request)).netloc, request.url.netloc, urlsplit(_base()).netloc}
                or not _allowed(target)):
            upstream.release()
            raise HTTPException(502, "Invalid editor redirect")
        output = {key: value for key, value in output.items() if key.lower() != "location"}
        output["location"] = "/onlyoffice/" + target + ("?" + parsed.query if parsed.query else "")
    if request.method == "HEAD":
        upstream.release()
        return Response(status_code=upstream.status, headers=output)

    async def stream():
        try:
            async for chunk in upstream.content.iter_chunked(64 * 1024):
                yield chunk
        finally:
            upstream.release()

    return StreamingResponse(stream(), status_code=upstream.status, headers=output)


@router.websocket("/{path:path}")
async def socket(websocket: WebSocket, path: str) -> None:
    if not _allowed(path, websocket=True):
        await websocket.close(code=4404)
        return
    try:
        session = await _session()
        url = re.sub(r"^http", "ws", _url(path, str(websocket.query_params)))
        upstream = await session.ws_connect(url, headers=_headers(websocket), max_msg_size=16 * 1024 * 1024)
    except (HTTPException, aiohttp.ClientError, asyncio.TimeoutError):
        await websocket.close(code=1013)
        return
    await websocket.accept()
    try:
        async def downlink():
            async for message in upstream:
                if message.type == aiohttp.WSMsgType.TEXT:
                    await websocket.send_text(message.data)
                elif message.type == aiohttp.WSMsgType.BINARY:
                    await websocket.send_bytes(message.data)

        async def uplink():
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                if message.get("text") is not None:
                    await upstream.send_str(message["text"])
                elif message.get("bytes") is not None:
                    await upstream.send_bytes(message["bytes"])

        tasks = {asyncio.create_task(downlink()), asyncio.create_task(uplink())}
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        await upstream.close()
        with suppress(RuntimeError):
            await websocket.close()
