"""Exact URLs retained for browser pages opened before a DSH runtime upgrade."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import Response

log = logging.getLogger(__name__)
_DEFAULT_DIRECTORY = "/opt/wangh/dsh-static-archive"
_SHA256 = re.compile(r"[0-9a-f]{64}")
_manifests: dict[str, dict[str, "ArchivedResource"]] = {}


@dataclass(frozen=True)
class ArchivedResource:
    sha256: str
    size: int
    content_type: str


@lru_cache(maxsize=4)
def _load_manifest(directory: str) -> dict[str, ArchivedResource]:
    """Load an immutable release manifest once, without scanning its blob directory."""
    path = Path(directory) / "manifest.json"
    if not path.is_file():
        _manifests[directory] = {}
        return _manifests[directory]
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("version") != 1 or not isinstance(document.get("resources"), dict):
        raise ValueError("Invalid DSH static archive manifest")
    resources = {}
    for url, item in document["resources"].items():
        if not isinstance(url, str) or not url.startswith(("/assets/", "/plugins/")):
            raise ValueError("Invalid DSH static archive URL")
        digest, size, content_type = item.get("sha256"), item.get("size"), item.get("content_type")
        if (
            not isinstance(digest, str) or _SHA256.fullmatch(digest) is None
            or not isinstance(size, int) or isinstance(size, bool) or size < 0
            or not isinstance(content_type, str) or "\r" in content_type or "\n" in content_type
        ):
            raise ValueError("Invalid DSH static archive resource")
        resources[url] = ArchivedResource(digest, size, content_type)
    _manifests[directory] = resources
    return resources


@lru_cache(maxsize=64)
def _verified_body(directory: str, digest: str, size: int) -> bytes:
    body = (Path(directory) / "blobs" / digest).read_bytes()
    if len(body) != size or hashlib.sha256(body).hexdigest() != digest:
        raise ValueError("DSH static archive blob failed integrity verification")
    return body


def verify_archive(directory: str) -> int:
    """Verify the complete image input before releasing its immutable archive."""
    resources = _load_manifest(directory)
    if not resources:
        raise ValueError("The DSH static archive is empty")
    for resource in resources.values():
        _verified_body(directory, resource.sha256, resource.size)
    return len(resources)


def _exact_resource_url(request: Request, wire_path: str) -> str | None:
    path = "/" + wire_path.lstrip("/")
    # FastAPI supplies a decoded route parameter. Do not let it turn an escaped
    # path into a hit for a different raw URL in the archive.
    try:
        expected_suffix = path.encode("ascii")
    except UnicodeEncodeError:
        return None
    raw_path = request.scope.get("raw_path", request.scope["path"].encode("utf-8"))
    if not raw_path.endswith(expected_suffix):
        return None
    query = request.scope.get("query_string", b"").decode("latin-1")
    return path + ("?" + query if query else "")


async def archived_static_response(request: Request, wire_path: str) -> Response | None:
    """Look up a static URL after its owning BFF route authenticates the user.

    Both the path and raw query must match. A miss leaves the existing upstream
    route in charge. Only a legacy hit reads and hashes a blob; all disk work
    runs outside the event loop, and a new page does one cached dictionary lookup.
    Release archives are immutable; replacing one requires a process restart.
    """
    if request.method not in {"GET", "HEAD"}:
        return None
    url = _exact_resource_url(request, wire_path)
    if url is None:
        return None
    directory = os.environ.get("DSH_STATIC_ARCHIVE_DIR", _DEFAULT_DIRECTORY)
    try:
        resources = _manifests.get(directory)
        if resources is None:
            resources = await asyncio.to_thread(_load_manifest, directory)
        resource = resources.get(url)
        if resource is None:
            return None
        body = await asyncio.to_thread(_verified_body, directory, resource.sha256, resource.size)
    except (OSError, ValueError, TypeError, AttributeError):
        # Never silently serve different upstream bytes for a known legacy URL.
        log.exception("DSH static archive could not serve an immutable resource")
        raise HTTPException(status_code=503, detail="DSH static resource unavailable") from None
    return Response(
        content=body if request.method == "GET" else b"",
        headers={
            "Content-Type": resource.content_type,
            "Content-Length": str(resource.size),
            "Cache-Control": "private, max-age=31536000, immutable",
            "ETag": f'"sha256-{resource.sha256}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
