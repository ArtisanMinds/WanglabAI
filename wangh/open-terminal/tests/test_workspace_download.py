import asyncio
import importlib
import importlib.metadata
import os
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from starlette.requests import ClientDisconnect


@pytest.fixture
def filesystem(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from open_terminal.utils.fs import UserFS

    return UserFS(home=str(tmp_path))


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "app" / "src"
    root.mkdir(parents=True)
    (root / "nested").mkdir()
    (root / "nested" / "report.bin").write_bytes(b"original\x00\xff\xfe")
    (root.parent / "private.bin").write_bytes(b"outside-private-content")
    return root


@pytest.fixture
def terminal(filesystem, monkeypatch, tmp_path):
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY_FILE", raising=False)
    monkeypatch.setenv("OPEN_TERMINAL_API_KEY", "download-test-key")
    monkeypatch.setenv("OPEN_TERMINAL_MULTI_USER", "false")
    monkeypatch.setenv("OPEN_TERMINAL_ENABLE_NOTEBOOKS", "false")
    monkeypatch.setenv("OPEN_TERMINAL_LOG_DIR", str(tmp_path / "logs"))
    version = importlib.metadata.version
    monkeypatch.setattr(
        importlib.metadata,
        "version",
        lambda name: "0.12.3" if name == "open-terminal" else version(name),
    )
    module = importlib.import_module("open_terminal.main")
    monkeypatch.setattr(module, "API_KEY", "download-test-key")
    # Credential checks live in dependencies.py and bind API_KEY at import.
    monkeypatch.setattr(importlib.import_module("open_terminal.dependencies"), "API_KEY", "download-test-key")
    return module


@pytest.mark.parametrize("alias_kind", ["file", "directory"])
def test_download_allows_links_that_resolve_inside_selected_directory(
    filesystem, workspace, alias_kind
):
    if alias_kind == "file":
        alias = workspace / "alias.bin"
        alias.symlink_to("nested/report.bin")
    else:
        (workspace / "alias").symlink_to("nested", target_is_directory=True)
        alias = workspace / "alias" / "report.bin"
    with filesystem.open_workspace_download(str(alias), str(workspace)) as stream:
        assert stream.read() == b"original\x00\xff\xfe"
        descriptor = stream.fileno()
    with pytest.raises(OSError):
        os.fstat(descriptor)


@pytest.mark.parametrize(
    "path_kind", ["relative", "absolute", "file_link", "directory_link"]
)
def test_download_rejects_escape_from_selected_subdirectory(
    filesystem, workspace, path_kind
):
    outside = workspace.parent / "private.bin"
    if path_kind == "relative":
        path = "../private.bin"
    elif path_kind == "absolute":
        path = str(outside)
    elif path_kind == "file_link":
        (workspace / "link.bin").symlink_to(outside)
        path = "link.bin"
    else:
        (workspace / "link").symlink_to(workspace.parent, target_is_directory=True)
        path = "link/private.bin"
    with pytest.raises(PermissionError, match="outside the selected workspace"):
        filesystem.open_workspace_download(path, str(workspace))


def test_download_rejects_workspace_root_replaced_with_a_link(filesystem, workspace):
    workspace.rename(workspace.parent / "original-src")
    workspace.symlink_to(workspace.parent, target_is_directory=True)
    with pytest.raises(PermissionError, match="Workspace directory"):
        filesystem.open_workspace_download("private.bin", str(workspace))


@pytest.mark.parametrize("swapped_part", ["file", "directory", "workspace", "ancestor"])
def test_download_cannot_follow_a_link_swapped_in_after_validation(
    filesystem, workspace, monkeypatch, swapped_part
):
    path = workspace / "nested" / "report.bin"
    realpath = os.path.realpath
    original_workspace = str(workspace)
    target = str(path)

    def resolve(value, *, strict=False):
        result = realpath(value, strict=strict)
        if value == target:
            if swapped_part == "file":
                path.rename(path.with_name("original.bin"))
                path.symlink_to(workspace.parent / "private.bin")
            else:
                replaced = {
                    "directory": workspace / "nested",
                    "workspace": workspace,
                    "ancestor": workspace.parent,
                }[swapped_part]
                original = replaced.with_name(replaced.name + "-original")
                replaced.rename(original)
                replaced.symlink_to(original, target_is_directory=True)
        return result

    descriptors_before = len(os.listdir("/proc/self/fd"))
    monkeypatch.setattr(os.path, "realpath", resolve)
    with pytest.raises(OSError):
        filesystem.open_workspace_download(target, original_workspace)
    assert len(os.listdir("/proc/self/fd")) == descriptors_before


@pytest.mark.parametrize("path_kind", ["missing", "directory", "fifo"])
def test_download_rejects_missing_and_nonregular_files_without_leaking_descriptors(
    filesystem, workspace, path_kind
):
    path = workspace / path_kind
    if path_kind == "directory":
        path.mkdir()
    elif path_kind == "fifo":
        os.mkfifo(path)
    descriptors_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(FileNotFoundError):
        filesystem.open_workspace_download(str(path), str(workspace))
    assert len(os.listdir("/proc/self/fd")) == descriptors_before


@pytest.mark.asyncio
async def test_download_route_requires_credentials_and_an_explicit_root(
    terminal, workspace
):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=terminal.app), base_url="http://executor.test"
    ) as client:
        query = {
            "path": str(workspace / "nested" / "report.bin"),
            "root": str(workspace),
        }
        assert (await client.get("/files/download", params=query)).status_code == 401
        headers = {"Authorization": "Bearer download-test-key"}
        assert (
            await client.get(
                "/files/download", params={"path": query["path"]}, headers=headers
            )
        ).status_code == 422
        response = await client.get("/files/download", params=query, headers=headers)
        assert response.status_code == 200
        assert response.content == b"original\x00\xff\xfe"
        assert response.headers["content-type"] == "application/octet-stream"
        (workspace / "link.bin").symlink_to(workspace.parent / "private.bin")
        response = await client.get(
            "/files/download",
            params={"path": str(workspace / "link.bin"), "root": str(workspace)},
            headers=headers,
        )
        assert response.status_code == 403
        assert b"outside-private-content" not in response.content


async def _receive():
    await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_download_streams_bounded_original_bytes_from_the_opened_file(
    terminal, filesystem, workspace
):
    original = b"\x00\xff" * (100 * 1024)
    path = workspace / "\u53d1\u7968.pdf"
    path.write_bytes(original)
    response = await terminal.download_file(
        path=str(path), root=str(workspace), fs=filesystem
    )
    path.rename(path.with_name("previous.pdf"))
    path.write_bytes(b"replacement")
    chunks = []

    async def send(message):
        if message["type"] == "http.response.body":
            chunks.append(message["body"])

    await response({"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}, _receive, send)
    assert b"".join(chunks) == original
    assert all(len(chunk) <= 64 * 1024 for chunk in chunks)
    assert response.stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["start", "send", "read", "cancel"])
async def test_download_closes_file_when_streaming_is_interrupted(
    terminal, filesystem, workspace, failure, monkeypatch
):
    stream = filesystem.open_workspace_download("nested/report.bin", str(workspace))
    if failure == "read":
        monkeypatch.setattr("starlette.responses.anyio.open_file", AsyncMock(side_effect=OSError("read failed")))
    response = terminal._WorkspaceDownloadResponse(stream)

    async def send(message):
        if failure == "start" or message["type"] == "http.response.body":
            if failure == "cancel":
                raise asyncio.CancelledError()
            raise BrokenPipeError("client disconnected")

    expected = asyncio.CancelledError if failure == "cancel" else ClientDisconnect
    with pytest.raises(expected):
        await response(
            {"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}, _receive, send
        )
    assert stream.closed


@pytest.mark.asyncio
async def test_download_closes_file_on_asgi_disconnect(terminal, filesystem, workspace):
    response = await terminal.download_file(
        path="nested/report.bin", root=str(workspace), fs=filesystem
    )

    async def disconnect():
        return {"type": "http.disconnect"}

    async def send(_message):
        await asyncio.Event().wait()

    await response({"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.3"}}, disconnect, send)
    assert response.stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["/files/download", "/files/view", "/files/serve"])
async def test_original_files_support_resume_if_range_and_head(terminal, filesystem, workspace, endpoint, monkeypatch):
    source = workspace / "nested/report.bin"
    original = source.read_bytes()
    monkeypatch.setattr(filesystem, "read", AsyncMock(side_effect=AssertionError("Whole-file reads are forbidden")))
    terminal.app.dependency_overrides[terminal.get_filesystem] = lambda: filesystem
    params = {"path": str(source), "root": str(workspace)}
    if endpoint == "/files/serve":
        endpoint += str(source)
        params = {}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=terminal.app), base_url="http://executor.test",
                                    headers={"Authorization": "Bearer download-test-key"}) as client:
            full = await client.get(endpoint, params=params)
            assert full.status_code == 200
            assert full.content == original
            assert full.headers["accept-ranges"] == "bytes"
            assert int(full.headers["content-length"]) == len(original)
            for range_value, expected in (("bytes=2-5", original[2:6]), ("bytes=5-", original[5:]), ("bytes=-3", original[-3:])):
                partial = await client.get(endpoint, params=params, headers={"Range": range_value, "If-Range": full.headers["etag"]})
                assert partial.status_code == 206
                assert partial.content == expected
                assert int(partial.headers["content-length"]) == len(expected)
            changed = await client.get(endpoint, params=params, headers={"Range": "bytes=2-", "If-Range": '"previous-version"'})
            assert changed.status_code == 200
            assert changed.content == original
            invalid = await client.get(endpoint, params=params, headers={"Range": "bytes=99999-"})
            assert invalid.status_code == 416
            assert invalid.headers["content-range"] == f"bytes */{len(original)}"
            multiple = await client.get(endpoint, params=params, headers={"Range": "bytes=0-1,5-6"})
            assert multiple.status_code == 206
            assert multiple.headers["content-type"].startswith("multipart/byteranges;")
            assert b"Content-Range: bytes 0-1/" in multiple.content
            assert b"Content-Range: bytes 5-6/" in multiple.content
            head = await client.head(endpoint, params=params)
            assert head.status_code == 200 and head.content == b""
            assert head.headers["content-length"] == full.headers["content-length"]
            empty = workspace / "empty.bin"
            empty.touch()
            empty_response = await client.get("/files/download", params={"path": str(empty), "root": str(workspace)})
            assert empty_response.status_code == 200 and empty_response.content == b""
    finally:
        terminal.app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_preview_limit_checks_open_file_before_any_range(terminal, filesystem, workspace):
    source = workspace / "nested/report.bin"
    terminal.app.dependency_overrides[terminal.get_filesystem] = lambda: filesystem
    params = {"path": str(source), "root": str(workspace), "max_bytes": 5}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=terminal.app), base_url="http://executor.test",
                                    headers={"Authorization": "Bearer download-test-key"}) as client:
            for method in ("GET", "HEAD"):
                oversized = await client.request(method, "/files/download", params=params, headers={"Range": "bytes=0-1"})
                assert oversized.status_code == 413
            params["max_bytes"] = source.stat().st_size
            partial = await client.get("/files/download", params=params, headers={"Range": "bytes=0-1"})
            assert partial.status_code == 206 and partial.content == source.read_bytes()[:2]
            params.pop("max_bytes")
            download = await client.get("/files/download", params=params)
            assert download.status_code == 200 and download.content == source.read_bytes()
    finally:
        terminal.app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_office_draft_cache_supports_authorized_head_and_ranges(terminal, monkeypatch, tmp_path):
    pdf = tmp_path / "preview.pdf"
    pdf.write_bytes(b"%PDF-1.7\nconverted office preview")
    key = "a" * 64

    async def convert(source, filename, cache_key):
        source.seek(0)
        assert source.read() == b"office source"
        assert filename == "report.docx" and cache_key == key
        return pdf.open("rb")

    monkeypatch.setattr(terminal, "render_office_preview", convert)
    monkeypatch.setattr(terminal, "cached_office_preview", lambda value: pdf.open("rb") if value == key else None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=terminal.app), base_url="http://executor.test") as client:
        assert (await client.get("/files/preview", params={"key": key})).status_code == 401
        client.headers["Authorization"] = "Bearer download-test-key"
        posted = await client.post("/files/preview", params={"key": key, "filename": "report.docx"}, content=b"office source")
        assert posted.status_code == 200 and posted.content == pdf.read_bytes()
        head = await client.head("/files/preview", params={"key": key})
        assert head.content == b"" and int(head.headers["content-length"]) == pdf.stat().st_size
        part = await client.get("/files/preview", params={"key": key}, headers={"Range": "bytes=0-7"})
        assert part.status_code == 206 and part.content == pdf.read_bytes()[:8]
        assert part.headers["content-type"] == "application/pdf"
        assert (await client.get("/files/preview", params={"key": "b" * 64})).status_code == 404

@pytest.mark.asyncio
async def test_workspace_archive_preserves_chinese_folders_empty_dirs_and_distinct_duplicate_names(terminal, filesystem, workspace):
    import zipfile

    folder = workspace / '中文 资料'
    folder.mkdir()
    (folder / 'empty').mkdir()
    (folder / '中文 file.txt').write_bytes(b'original bytes')
    second = workspace / 'second'
    second.mkdir()
    (second / '中文 file.txt').write_bytes(b'second bytes')
    response = await terminal.archive_workspace_paths(terminal.ArchiveRequest(
        paths=[str(folder), str(second / '中文 file.txt'), str(folder / '中文 file.txt')],
        roots=[str(workspace)] * 3, names=['中文 资料', 'same.txt', 'same.txt']), filesystem)
    try:
        assert response.headers['content-disposition'] == 'attachment; filename="download.zip"'
        with zipfile.ZipFile(response.path) as archive:
            assert archive.read('中文 资料/中文 file.txt') == b'original bytes'
            assert '中文 资料/empty/' in archive.namelist()
            assert archive.read('same.txt') == b'second bytes'
            assert archive.read('same.txt (2)') == b'original bytes'
    finally:
        os.unlink(response.path)


@pytest.mark.asyncio
async def test_workspace_archive_single_chinese_directory_builds_a_valid_response(terminal, filesystem, workspace):
    directory = workspace / '目录 空格'
    directory.mkdir()
    response = await terminal.archive_workspace_paths(terminal.ArchiveRequest(
        paths=[str(directory)], roots=[str(workspace)], names=['目录 空格']), filesystem)
    try:
        assert response.headers['content-disposition'] == 'attachment; filename="download.zip"'
    finally:
        os.unlink(response.path)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['file', 'directory', 'selected-directory'])
async def test_workspace_archive_never_includes_a_link_outside_its_root(terminal, filesystem, workspace, kind):
    import zipfile

    target = workspace / 'nested'
    if kind == 'file':
        (target / 'escape.bin').symlink_to(workspace.parent / 'private.bin')
    elif kind == 'directory':
        (target / 'escape').symlink_to(workspace.parent, target_is_directory=True)
    else:
        target = workspace / 'escape'
        target.symlink_to(workspace.parent, target_is_directory=True)
    request = terminal.ArchiveRequest(paths=[str(target)], roots=[str(workspace)], names=['selected'])
    if kind != 'directory':
        with pytest.raises(terminal.HTTPException) as error:
            await terminal.archive_workspace_paths(request, filesystem)
        assert error.value.status_code == 403
    else:
        response = await terminal.archive_workspace_paths(request, filesystem)
        try:
            with zipfile.ZipFile(response.path) as archive:
                assert archive.namelist() == ['selected/', 'selected/report.bin']
                assert archive.read('selected/report.bin') == b'original\x00\xff\xfe'
        finally:
            os.unlink(response.path)


@pytest.mark.asyncio
async def test_workspace_archive_requires_roots_and_excludes_private_directories(terminal, filesystem, workspace):
    import zipfile

    with pytest.raises(terminal.HTTPException) as error:
        await terminal.archive_workspace_paths(terminal.ArchiveRequest(paths=[str(workspace)]), filesystem)
    assert error.value.status_code == 400
    private = workspace / 'nested' / '.dsh'
    private.mkdir()
    (private / 'internal.txt').write_bytes(b'private')
    response = await terminal.archive_workspace_paths(terminal.ArchiveRequest(
        paths=[str(workspace / 'nested')], roots=[str(workspace)], names=['nested'], exclude=['.dsh']), filesystem)
    try:
        with zipfile.ZipFile(response.path) as archive:
            assert archive.namelist() == ['nested/', 'nested/report.bin']
    finally:
        os.unlink(response.path)
