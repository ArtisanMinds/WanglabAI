import importlib.util
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from wangh.runtime import gateway

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "terminals"))
_SPEC = importlib.util.spec_from_file_location("trash_retention_backend", _ROOT / "runtime/terminals_backend.py")
backend = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backend)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    workspace = tmp_path / "owner"
    workspace.mkdir()
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(backend, "_agent_workspace_path", lambda user: tmp_path / user)
    monkeypatch.setattr(backend.time, "time", lambda: 1_800_000_000)
    return workspace


def recycle(workspace, name, identifier, age_days=30):
    source = workspace / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"retained file")
    gateway._trash_workspace_entry(str(source), identifier)
    metadata_path = workspace / ".wangh-trash" / identifier / "metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["deleted_at"] = int(backend.time.time() * 1000) - age_days * 24 * 60 * 60 * 1000
    metadata_path.write_text(json.dumps(metadata))
    return {"trash_id": identifier, "original_path": name, "deleted_at": metadata["deleted_at"]}


def test_retention_boundary_and_per_owner_scope(workspace):
    due = recycle(workspace, "due.bin", "a" * 32)
    fresh = recycle(workspace, "fresh.bin", "b" * 32, age_days=29)
    assert backend._maintain_agent_trash("other", "list") == {"entries": [], "cursor": None}
    page = backend._maintain_agent_trash("owner", "list")
    assert page["entries"] == [{**due, "purged": False}]
    result = backend._maintain_agent_trash("owner", "purge", entries=[fresh, due])
    assert result["completed"] == [due["trash_id"]]
    assert (workspace / ".wangh-trash" / fresh["trash_id"] / "payload").read_bytes() == b"retained file"


def test_old_trash_is_discovered_in_bounded_pages(workspace):
    for index in range(35):
        recycle(workspace, f"file-{index}.bin", f"{index:032x}")
    page = backend._maintain_agent_trash("owner", "list")
    assert len(page["entries"]) == 32
    following = backend._maintain_agent_trash("owner", "list", after=page["cursor"])
    assert len(following["entries"]) == 3 and following["cursor"] is None
    assert len({entry["trash_id"] for entry in page["entries"] + following["entries"]}) == 35


def test_restored_and_replaced_entries_are_not_purged(workspace):
    old = recycle(workspace, "report.bin", "a" * 32)
    gateway._restore_workspace_entry(old["trash_id"])
    replacement = recycle(workspace, "report.bin", "b" * 32, age_days=1)
    assert backend._maintain_agent_trash("owner", "purge", entries=[old])["completed"] == []
    assert (workspace / ".wangh-trash" / replacement["trash_id"] / "payload").exists()
    forged = {**replacement, "deleted_at": old["deleted_at"]}
    assert backend._maintain_agent_trash("owner", "purge", entries=[forged])["completed"] == []


def test_purge_receipts_survive_a_crash_until_ledger_acknowledgement(workspace):
    entry = recycle(workspace, "report.bin", "a" * 32)
    for _ in range(2):
        assert backend._maintain_agent_trash("owner", "purge", entries=[entry])["completed"] == [entry["trash_id"]]
    assert gateway._workspace_trash(str(workspace)) == []
    with pytest.raises(HTTPException) as error:
        gateway._restore_workspace_entry(entry["trash_id"])
    assert error.value.status_code == 404
    pending = backend._maintain_agent_trash("owner", "list")["entries"]
    assert pending == [{**entry, "purged": True}]
    backend._maintain_agent_trash("owner", "ack", entries=pending)
    assert not (workspace / ".wangh-trash" / entry["trash_id"]).exists()
    assert (workspace / ".wangh-trash" / ".lock").exists()


def test_manager_and_executor_serialize_restore(workspace):
    entry = recycle(workspace, "report.bin", "a" * 32)
    started = Event()

    def restore():
        started.set()
        return gateway._restore_workspace_entry(entry["trash_id"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        with backend._locked_agent_trash(workspace / ".wangh-trash"):
            future = pool.submit(restore)
            assert started.wait(1)
            assert not future.done()
        assert future.result(timeout=2)["trash_id"] == entry["trash_id"]
    assert (workspace / "report.bin").read_bytes() == b"retained file"


def test_retention_does_not_follow_workspace_or_payload_symlinks(workspace):
    outside = workspace.parent / "outside"
    outside.mkdir()
    protected = outside / "keep.bin"
    protected.write_bytes(b"never remove")
    entry = recycle(workspace, "report.bin", "a" * 32)
    payload = workspace / ".wangh-trash" / entry["trash_id"] / "payload"
    payload.unlink()
    payload.symlink_to(protected)
    backend._maintain_agent_trash("owner", "purge", entries=[entry])
    assert protected.read_bytes() == b"never remove"
    trash = workspace / ".wangh-trash"
    trash.rename(workspace / "original-trash")
    trash.symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        backend._maintain_agent_trash("owner", "list")
    assert protected.read_bytes() == b"never remove"


def test_manual_purge_keeps_the_shared_lock_and_pending_receipts_hidden(workspace):
    entry = recycle(workspace, "report.bin", "a" * 32)
    lock = workspace / ".wangh-trash" / ".lock"
    inode = lock.stat().st_ino
    gateway._purge_trash_entries(None)
    assert lock.stat().st_ino == inode
    assert backend._maintain_agent_trash("owner", "purge", entries=[entry])["completed"] == []


@pytest.mark.skipif(os.geteuid() != 0, reason="Owner handoff is performed by the root storage manager")
def test_manager_created_metadata_remains_readable_by_executor_owner(workspace):
    entry = recycle(workspace, "report.bin", "a" * 32)
    trash = workspace / ".wangh-trash"
    bucket = trash / entry["trash_id"]
    os.chown(trash, 1000, 1000)
    os.chown(bucket, 1000, 1000)
    backend._maintain_agent_trash("owner", "purge", entries=[entry])
    assert (trash / ".lock").stat().st_uid == 1000
    assert (bucket / "metadata.json").stat().st_uid == 1000


def test_retention_management_route_requires_the_admin_key(monkeypatch):
    spec = importlib.util.spec_from_file_location("trash_retention_proxy", _ROOT / "runtime/terminals_proxy.py")
    proxy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proxy)
    monkeypatch.setattr(proxy.settings, "api_key", "admin-test-key")
    app = FastAPI()
    app.include_router(proxy.router)
    maintain = AsyncMock(return_value={"entries": [], "cursor": None})
    app.state.backend = SimpleNamespace(maintain_agent_trash=maintain)
    body = {"user_id": "a" * 64, "operation": "list"}
    with TestClient(app) as client:
        for headers, expected in (
            ({}, 401),
            ({"Authorization": "Bearer user-jwt", "X-User-Id": "a" * 64}, 403),
            ({"Authorization": "Bearer admin-test-key", "X-User-Id": "a" * 64}, 403),
        ):
            assert client.post("/api/v1/agent-workspaces/trash", json=body, headers=headers).status_code == expected
        maintain.assert_not_awaited()
        headers = {"Authorization": "Bearer admin-test-key"}
        assert client.post("/api/v1/agent-workspaces/trash", json=body, headers=headers).status_code == 200
        assert client.post("/api/v1/agent-workspaces/trash", json={**body, "user_id": "../../other"}, headers=headers).status_code == 400
        assert client.post("/api/v1/agent-workspaces/trash", json={**body, "operation": []}, headers=headers).status_code == 400


def test_orphan_directories_are_listed_and_recycled_in_the_executor_trash_format(workspace, monkeypatch):
    for path in (".folders/gone/report.md", ".wangh/chats/" + "c" * 64 + "/a.txt"):
        target = workspace / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("kept")
    (workspace / ".folders/link").symlink_to(workspace / ".folders/gone")
    listed = backend._maintain_agent_orphans("owner", "list")
    assert sorted(item["path"] for item in listed["entries"]) == [".folders/gone", ".wangh/chats/" + "c" * 64]
    with pytest.raises(ValueError):
        backend._maintain_agent_orphans("owner", "recycle", paths=["../escape"])
    with pytest.raises(ValueError):
        backend._maintain_agent_orphans("owner", "recycle", paths=[".projects/7"])
    result = backend._maintain_agent_orphans("owner", "recycle", paths=[".folders/gone", ".folders/link", ".folders/missing"])
    assert [item["path"] for item in result["recycled"]] == [".folders/gone"]
    assert not (workspace / ".folders/gone").exists() and (workspace / ".folders/link").is_symlink()
    trash_id = result["recycled"][0]["trash_id"]
    # The executor's own restore reads the recycled entry back to its folder.
    monkeypatch.setattr(gateway, "_workspace_root", lambda: workspace)
    gateway._restore_workspace_entry(trash_id)
    assert (workspace / ".folders/gone/report.md").read_text() == "kept"
