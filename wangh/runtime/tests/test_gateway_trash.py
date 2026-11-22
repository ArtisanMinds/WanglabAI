import os
import asyncio
import errno
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient

from wangh.runtime import gateway


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setenv("AGENT_WORKSPACE", str(root))
    return root


def test_soft_delete_moves_bytes_inside_the_quota_workspace(workspace: Path):
    source = workspace / "project" / "report.txt"
    source.parent.mkdir()
    source.write_bytes(b"durable report")
    before = gateway._workspace_used_bytes(workspace)

    result = gateway._trash_workspace_entry(str(source), "a" * 32)

    assert result["workspace_path"] == "project/report.txt"
    assert result["type"] == "file"
    assert not source.exists()
    assert (workspace / ".wangh-trash" / ("a" * 32) / "payload").read_bytes() == b"durable report"
    assert gateway._workspace_used_bytes(workspace) >= before


def test_restore_reverses_a_soft_delete(workspace: Path):
    source = workspace / "notes.txt"
    source.write_text("keep", encoding="utf-8")
    gateway._trash_workspace_entry(str(source), "b" * 32)

    restored = gateway._restore_workspace_entry("b" * 32)

    assert restored["workspace_path"] == "notes.txt"
    assert source.read_text(encoding="utf-8") == "keep"
    assert not (workspace / ".wangh-trash" / ("b" * 32)).exists()


def test_trashed_file_preview_retains_bytes_and_enforces_workspace(workspace, monkeypatch):
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    scope = workspace / ".folders/notes"
    scope.mkdir(parents=True)
    source = scope / "report.md"
    source.write_bytes(b"# Original source\n")
    trash_id = "d" * 32
    gateway._trash_workspace_entry(str(source), trash_id, str(scope))
    request = SimpleNamespace(headers={})
    response = asyncio.run(gateway.download_trash_entry(request, trash_id, str(scope)))
    assert Path(response.path).read_bytes() == b"# Original source\n"
    assert response.filename == "report.md"
    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway.download_trash_entry(request, trash_id, str(workspace / ".folders/other")))
    assert error.value.status_code == 403
    gateway._purge_trash_entries([trash_id], str(scope))
    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway.download_trash_entry(request, trash_id, str(scope)))
    assert error.value.status_code == 404


def test_trashed_file_preview_rejects_symlink_payload(workspace, monkeypatch):
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    scope = workspace / ".folders/notes"
    scope.mkdir(parents=True)
    (scope / "target.txt").write_text("private")
    source = scope / "link.txt"
    source.symlink_to(scope / "target.txt")
    trash_id = "e" * 32
    gateway._trash_workspace_entry(str(source), trash_id, str(scope))
    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway.download_trash_entry(SimpleNamespace(headers={}), trash_id, str(scope)))
    assert error.value.status_code == 404


def test_storage_counts_named_workspaces_and_their_trash_but_excludes_default(workspace, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "projects")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "1024")
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    first = workspace / ".projects/1"
    second = workspace / ".folders/notes"
    default = workspace / ".wangh/chats/default"
    for directory in (first, second, default):
        directory.mkdir(parents=True)
    (first / "file.txt").write_bytes(b"a" * 20)
    (first / "nested").mkdir()
    (first / "nested/old.txt").write_bytes(b"b" * 30)
    (second / "file.txt").write_bytes(b"c" * 50)
    (default / "file.txt").write_bytes(b"d" * 2000)
    gateway._trash_workspace_entry(str(first / "nested"), "1" * 32, str(first))
    gateway._trash_workspace_entry(str(default / "file.txt"), "2" * 32, str(default))

    result = asyncio.run(gateway.workspace_storage(SimpleNamespace(headers={}), str(first)))
    assert (result["active_bytes"], result["deleted_bytes"], result["object_count"]) == (20, 30, 1)
    assert result["used_bytes"] == 50
    assert result["quota_used_bytes"] == 100
    assert result["quota_bytes"] == 1024
    assert [entry["trash_id"] for entry in result["trash"]] == ["1" * 32]
    folder = asyncio.run(gateway.workspace_storage(SimpleNamespace(headers={}), str(second)))
    assert folder["quota_used_bytes"] == 100
    assert folder["quota_bytes"] == 1024
    unmetered = asyncio.run(gateway.workspace_storage(SimpleNamespace(headers={}), str(default)))
    assert unmetered["used_bytes"] == 2000
    assert unmetered["quota_bytes"] == 0
    assert unmetered["hard_limit"] is False


def test_soft_upload_quota_includes_folders_and_excludes_default(workspace, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "projects")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "3")
    monkeypatch.delenv("AGENT_WORKSPACE_HARD_QUOTA", raising=False)
    folder = workspace / ".folders/notes"
    folder.mkdir(parents=True)
    (folder / "existing.txt").write_bytes(b"abc")
    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway._store_upload(str(folder), UploadFile(filename="new.txt", file=BytesIO(b"d"))))
    assert error.value.status_code == 413
    assert not (folder / "new.txt").exists()
    default = workspace / ".wangh/chats/default"
    stored = asyncio.run(gateway._store_upload(str(default), UploadFile(filename="new.txt", file=BytesIO(b"unmetered"))))
    assert Path(stored["path"]).read_bytes() == b"unmetered"


def test_workspace_upload_reserves_bytes_used_by_writing_projects(workspace, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "projects")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "9")
    monkeypatch.setenv("AGENT_WORKSPACE_HARD_QUOTA", "1")
    monkeypatch.setenv("AGENT_WORKSPACE_PROJECT_ID", "10")
    folder = workspace / ".folders/notes"
    folder.mkdir(parents=True)
    (folder / "existing.txt").write_bytes(b"abc")
    with TestClient(gateway.app) as client:
        headers = {"x-writing-storage-bytes": "5"}
        params = {"directory": str(folder)}
        blocked = client.post("/files/upload", headers=headers, params=params, files={"file": ("large.txt", b"de")})
        assert blocked.status_code == 413
        exact = client.post("/files/upload", headers=headers, params=params, files={"file": ("fits.txt", b"d")})
        assert exact.status_code == 200 and exact.json()["size"] == 1
    assert not (folder / "large.txt").exists()


@pytest.mark.parametrize("reported_size", [None, 5])
def test_upload_rejects_oversize_metadata_and_actual_bytes_without_residue(workspace, monkeypatch, reported_size):
    monkeypatch.setattr(gateway, "MAX_UPLOAD_BYTES", 4)
    uploaded = UploadFile(filename="large.txt", file=BytesIO(b"12345"), size=reported_size)
    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway._store_upload(str(workspace), uploaded))
    assert error.value.status_code == 413
    assert list(workspace.iterdir()) == []
    assert uploaded.file.closed


def test_upload_allows_the_exact_limit_and_rejects_insufficient_disk_space(workspace, monkeypatch):
    monkeypatch.setattr(gateway, "MAX_UPLOAD_BYTES", 4)
    uploaded = UploadFile(filename="exact.txt", file=BytesIO(b"1234"), size=4)
    result = asyncio.run(gateway._store_upload(str(workspace), uploaded))
    assert Path(result["path"]).read_bytes() == b"1234"
    monkeypatch.setattr(gateway, "_workspace_pool", lambda root: {"available_bytes": 0})
    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway._store_upload(str(workspace), UploadFile(filename="full.txt", file=BytesIO(b"1"), size=1)))
    assert error.value.status_code == 507
    assert [entry.name for entry in workspace.iterdir()] == ["exact.txt"]


def test_workspace_upload_http_checks_size_and_space_before_commit(workspace, monkeypatch):
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    monkeypatch.setattr(gateway, "MAX_UPLOAD_BYTES", 4)
    with TestClient(gateway.app) as client:
        oversized = client.post("/files/upload?directory=.", files={"file": ("large.txt", b"12345")}, headers={"X-File-Size": "5"})
        assert oversized.status_code == 413
        assert list(workspace.iterdir()) == []
        accepted = client.post("/files/upload?directory=.", files={"file": ("exact.txt", b"1234")}, headers={"X-File-Size": "4"})
        assert accepted.status_code == 200
        assert (workspace / "exact.txt").read_bytes() == b"1234"
        monkeypatch.setattr(gateway.shutil, "disk_usage", lambda path: SimpleNamespace(free=0))
        full = client.post("/files/upload?directory=.", files={"file": ("full.txt", b"1")}, headers={"X-File-Size": "1"})
        assert full.status_code == 507
        assert [entry.name for entry in workspace.iterdir()] == ["exact.txt"]


@pytest.mark.parametrize("directory", [False, True])
@pytest.mark.parametrize("cross_device", [False, True])
def test_moving_into_a_metered_folder_checks_quota_before_moving(workspace, monkeypatch, directory, cross_device):
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "projects")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "3")
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    folder = workspace / ".folders/notes"
    folder.mkdir(parents=True)
    (folder / "existing.txt").write_bytes(b"abc")
    source = workspace / ".wangh/chats/default/source"
    source.parent.mkdir(parents=True)
    if directory:
        source.mkdir()
        (source / "file.txt").write_bytes(b"new")
    else:
        source.write_bytes(b"new")
    destination = folder / "moved"
    rename = gateway.os.rename

    def move_between_mounts(src, dst, *args, **kwargs):
        if cross_device and Path(src) == source and Path(dst) == destination:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(gateway.os, "rename", move_between_mounts)

    async def body():
        return {"source": str(source), "destination": str(destination)}

    request = SimpleNamespace(headers={}, json=body)
    with pytest.raises(HTTPException) as error:
        asyncio.run(gateway.move_workspace_entry(request))
    assert error.value.status_code == 413
    assert source.exists() and not destination.exists()
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "6")
    asyncio.run(gateway.move_workspace_entry(request))
    assert not source.exists() and destination.exists()
    assert (destination / "file.txt" if directory else destination).read_bytes() == b"new"


@pytest.mark.parametrize("directory", [False, True])
def test_cross_device_move_preserves_source_when_copy_fails(workspace, monkeypatch, directory):
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "0")
    source = workspace / "source"
    if directory:
        source.mkdir()
        original = source / "file.txt"
    else:
        original = source
    original.write_bytes(b"retained original")
    destination = workspace / "destination"
    rename = gateway.os.rename
    copyfile = gateway.shutil.copyfile

    def move_between_mounts(src, dst, *args, **kwargs):
        if Path(src) == source and Path(dst) == destination:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return rename(src, dst, *args, **kwargs)

    def fail_copy(_src, dst, **_kwargs):
        Path(dst).write_bytes(b"partial")
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(gateway.os, "rename", move_between_mounts)
    monkeypatch.setattr(gateway.shutil, "copyfile", fail_copy)

    async def body():
        return {"source": str(source), "destination": str(destination)}

    with pytest.raises(OSError):
        asyncio.run(gateway.move_workspace_entry(SimpleNamespace(headers={}, json=body)))
    assert original.read_bytes() == b"retained original"
    assert not destination.exists()
    assert not list(workspace.glob(".wangh-move-*"))

    monkeypatch.setattr(gateway.shutil, "copyfile", copyfile)
    asyncio.run(gateway.move_workspace_entry(SimpleNamespace(headers={}, json=body)))
    assert (destination / "file.txt" if directory else destination).read_bytes() == b"retained original"
    assert not source.exists()
    assert not list(workspace.glob(".wangh-move-*"))


@pytest.mark.parametrize("directory", [False, True])
def test_cross_device_move_preserves_source_when_publication_fails(workspace, monkeypatch, directory):
    source = workspace / "source"
    if directory:
        source.mkdir()
    original = source / "file.txt" if directory else source
    original.write_bytes(b"retained original")
    destination = workspace / "destination"
    rename = gateway.os.rename
    fail_publication = True

    def move_between_mounts(src, dst, *args, **kwargs):
        if Path(src) == source:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        if Path(dst) == destination and fail_publication:
            raise OSError(errno.EIO, "Publication failed")
        return rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(gateway.os, "rename", move_between_mounts)
    with pytest.raises(OSError, match="Publication failed"):
        gateway._move_workspace_path(source, destination)
    assert original.read_bytes() == b"retained original"
    assert not destination.exists()
    assert not list(workspace.glob(".wangh-move-*"))

    fail_publication = False
    gateway._move_workspace_path(source, destination)
    assert (destination / "file.txt" if directory else destination).read_bytes() == b"retained original"
    assert not source.exists()


def test_cross_device_move_retains_complete_destination_when_source_removal_fails(workspace, monkeypatch):
    source = workspace / "source"
    source.write_bytes(b"complete copy")
    destination = workspace / "destination"
    rename = gateway.os.rename
    unlink = Path.unlink

    def move_between_mounts(src, dst, *args, **kwargs):
        if Path(src) == source:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return rename(src, dst, *args, **kwargs)

    def fail_source_removal(path, *args, **kwargs):
        if path == source:
            raise OSError(errno.EIO, "Source removal failed")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(gateway.os, "rename", move_between_mounts)
    monkeypatch.setattr(Path, "unlink", fail_source_removal)
    with pytest.raises(OSError, match="Source removal failed"):
        gateway._move_workspace_path(source, destination)
    assert source.read_bytes() == destination.read_bytes() == b"complete copy"
    assert not list(workspace.glob(".wangh-move-*"))


def test_scoped_trash_purge_preserves_other_workspaces(workspace):
    for name, trash_id in (("one", "3" * 32), ("two", "4" * 32)):
        directory = workspace / name
        directory.mkdir()
        (directory / "file.txt").write_text(name)
        gateway._trash_workspace_entry(str(directory / "file.txt"), trash_id)
    with pytest.raises(HTTPException) as error:
        gateway._purge_trash_entries(["4" * 32], str(workspace / "one"))
    assert error.value.status_code == 403
    assert gateway._purge_trash_entries(None, str(workspace / "one")) == {"purged": 1}
    assert (workspace / ".wangh-trash" / ("4" * 32) / "payload").read_text() == "two"


def test_storage_batch_measures_nested_roots_once_and_counts_trash(workspace, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "projects")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "1024")
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    root = workspace / ".folders/project"
    child = root / "src"
    child.mkdir(parents=True)
    (root / "notes.txt").write_bytes(b"a" * 10)
    (child / "main.py").write_bytes(b"b" * 20)
    (root / "old.txt").write_bytes(b"c" * 30)
    gateway._trash_workspace_entry(str(root / "old.txt"), "6" * 32, str(root))
    seen = []
    scandir = os.scandir

    def tracked(path):
        seen.append(str(path))
        return scandir(path)

    async def body():
        return {"roots": [str(root), str(child)]}

    monkeypatch.setattr(os, "scandir", tracked)
    result = asyncio.run(gateway.workspace_storage_batch(SimpleNamespace(headers={}, json=body)))
    assert seen.count(str(child)) == 1
    assert result["quota_used_bytes"] == 60
    assert result["available_bytes"] == 964
    assert result["scopes"][str(root)]["used_bytes"] == 60
    assert result["scopes"][str(root)]["quota_used_bytes"] == 60
    assert result["scopes"][str(root)]["directories"] == {"src": 20}
    assert result["scopes"][str(child)]["used_bytes"] == 20


def test_trash_scope_normalizes_original_paths(workspace):
    (workspace / "one").mkdir()
    (workspace / "two").mkdir()
    (workspace / "two/file.txt").write_text("two")
    gateway._trash_workspace_entry(str(workspace / "two/file.txt"), "5" * 32)
    metadata_path = workspace / ".wangh-trash" / ("5" * 32) / "metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["original_path"] = "one/../two/file.txt"
    metadata_path.write_text(json.dumps(metadata))
    assert gateway._workspace_trash(str(workspace / "one")) == []


def test_purge_is_the_only_operation_that_removes_trashed_bytes(workspace: Path):
    for trash_id, name in (("c" * 32, "one.bin"), ("d" * 32, "two.bin")):
        source = workspace / name
        source.write_bytes(b"x" * 16)
        gateway._trash_workspace_entry(str(source), trash_id)
    used_with_trash = gateway._workspace_used_bytes(workspace)

    result = gateway._purge_trash_entries(["c" * 32])

    assert result == {"purged": 1}
    assert not (workspace / ".wangh-trash" / ("c" * 32)).exists()
    assert (workspace / ".wangh-trash" / ("d" * 32)).exists()
    assert gateway._workspace_used_bytes(workspace) < used_with_trash


def test_trash_rejects_root_reserved_and_symlink_escape(workspace: Path, tmp_path: Path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (workspace / "escape").symlink_to(outside)

    for path in (workspace, workspace / ".wangh-trash", workspace / "escape"):
        with pytest.raises(HTTPException) as caught:
            gateway._trash_workspace_entry(str(path), "e" * 32)
        assert caught.value.status_code == 400


def test_upload_cannot_claim_the_reserved_trash_path(workspace: Path):
    with pytest.raises(HTTPException) as caught:
        gateway._upload_destination(".", ".wangh-trash")
    assert caught.value.status_code == 400


def test_scoped_trash_rejects_another_chat_and_symlink_target(workspace: Path):
    first = workspace / "first"
    second = workspace / "second"
    first.mkdir()
    second.mkdir()
    source = second / "report.txt"
    source.write_text("keep")
    (first / "link").symlink_to(source)
    for candidate in (source, first / "link", first):
        with pytest.raises(HTTPException) as error:
            gateway._trash_workspace_entry(str(candidate), "f" * 32, str(first))
        assert error.value.status_code == 403
    assert source.read_text() == "keep"


def test_recycling_an_internal_symlink_preserves_its_target(workspace: Path):
    source = workspace / "report.txt"
    source.write_text("keep")
    link = workspace / "link.txt"
    link.symlink_to(source)
    gateway._trash_workspace_entry(str(link), "f" * 32)
    assert source.read_text() == "keep"
    assert not link.is_symlink()
    gateway._restore_workspace_entry("f" * 32)
    assert link.is_symlink()


def test_hidden_folders_keep_their_files_but_leave_the_quota(workspace, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "projects")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "10")
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    library = workspace / ".folders/library"
    notes = workspace / ".folders/notes"
    library.mkdir(parents=True)
    notes.mkdir(parents=True)
    (library / "paper.pdf").write_bytes(b"12345678")
    (notes / "a.txt").write_bytes(b"ab")
    assert gateway._quota_used_bytes() == 10
    with TestClient(gateway.app) as client:
        assert client.put("/workspace/quota-exempt", json={"roots": [str(library)]}).status_code == 200
        assert gateway._quota_used_bytes() == 2
        usage = client.post("/workspace/storage/batch", json={"roots": [str(library)]}).json()
        assert usage["quota_used_bytes"] == 2 and usage["scopes"][str(library)]["used_bytes"] == 8
        assert usage["scopes"][str(library)]["quota_used_bytes"] == 0
        # The files are untouched; uploads elsewhere now fit.
        assert (library / "paper.pdf").read_bytes() == b"12345678"
        asyncio.run(gateway._store_upload(str(notes), UploadFile(filename="b.txt", file=BytesIO(b"1234"))))
        assert client.put("/workspace/quota-exempt", json={"roots": []}).status_code == 200
        assert gateway._quota_used_bytes() == 14
