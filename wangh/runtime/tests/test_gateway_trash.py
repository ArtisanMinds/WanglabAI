import os
from pathlib import Path

import pytest
from fastapi import HTTPException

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
