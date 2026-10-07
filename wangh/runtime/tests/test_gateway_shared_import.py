from pathlib import Path

import pytest
from fastapi import HTTPException

from wangh.runtime import gateway


@pytest.fixture
def folders(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    source = workspace / ".wangh/chats/old"
    target = workspace / ".folders/shared"
    source.mkdir(parents=True)
    target.mkdir(parents=True)
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "0")
    return source, target


def test_import_keeps_files_at_folder_root_and_preserves_originals(folders):
    source, target = folders
    for name in ("paper.md", ".env", ".git/config", "nested/data.csv"):
        file = source / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(name)
    for name in (".wangh/history", ".wangh-runtime/cache", ".cache/private", ".dsh/session"):
        file = source / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("private")
    result = gateway._import_workspace_files(str(source), str(target))
    assert result["copied"] == 4
    for name in ("paper.md", ".env", ".git/config", "nested/data.csv"):
        assert (source / name).read_text() == (target / name).read_text() == name
    assert not (target / ".wangh/history").exists()
    assert not (target / ".cache").exists()
    assert not (target / ".dsh").exists()
    assert {p.name for p in target.iterdir()} == {"paper.md", ".env", ".git", "nested", ".wangh"}


def test_collisions_and_old_paths_share_the_same_canonical_bytes(folders):
    source, target = folders
    (source / "report.md").write_text("imported")
    (target / "report.md").write_text("existing")
    gateway._import_workspace_files(str(source), str(target))
    assert (target / "report.md").read_text() == "existing"
    assert (target / "report (1).md").read_text() == "imported"
    claims = {"cwd": str(target), "sandbox_mode": "workspace-write"}
    original_path = str(source / "report.md")
    resolved = gateway._executor_fs_operation(claims, {"action": "resolve", "path": original_path})
    assert resolved["targetKey"] == str(target / "report (1).md")
    gateway._executor_fs_operation(claims, {"action": "writeText", "target": original_path, "content": "edited"})
    assert (target / "report (1).md").read_text() == "edited"
    assert (source / "report.md").read_text() == "imported"
    assert gateway._executor_path(claims, "new.md", cwd=str(source)) == target / "new.md"
    assert gateway._executor_path(claims, str(source / "new.md")) == target / "new.md"


def test_branches_reuse_finished_import_without_scanning_or_writing(folders, monkeypatch):
    source, target = folders
    (source / "file.txt").write_text("first")
    gateway._import_workspace_files(str(source), str(target))
    (target / "file.txt").write_text("shared edit")
    (source / "later.txt").write_text("legacy root no longer receives shared writes")

    def refused(*_args, **_kwargs):
        raise AssertionError("Completed imports must not traverse or rewrite receipts")

    monkeypatch.setattr(Path, "iterdir", refused)
    monkeypatch.setattr(gateway, "_write_import_receipt", refused)
    result = gateway._import_workspace_files(str(source), str(target))
    assert result["copied"] == 0 and result["reused"] == 1
    assert (target / "file.txt").read_text() == "shared edit"
    assert not (target / "later.txt").exists()


def test_retry_recovers_published_file_after_receipt_failure(folders, monkeypatch):
    source, target = folders
    (source / "file.txt").write_text("original")
    write = gateway._write_import_receipt
    interrupted = False

    def fail_once(path, value):
        nonlocal interrupted
        if value.get("type") == "file" and value.get("state") == "completed" and not interrupted:
            interrupted = True
            raise OSError("simulated process interruption after file publication")
        return write(path, value)

    monkeypatch.setattr(gateway, "_write_import_receipt", fail_once)
    with pytest.raises(OSError):
        gateway._import_workspace_files(str(source), str(target))
    assert (target / "file.txt").read_text() == "original"
    result = gateway._import_workspace_files(str(source), str(target))
    assert result["copied"] == 0 and result["reused"] == 1
    assert sorted(p.name for p in target.iterdir()) == [".wangh", "file.txt"]
    assert gateway._resolve_imported_workspace_path(target, source / "file.txt") == target / "file.txt"


def test_directory_file_conflict_keeps_both_and_aliases_nested_files(folders):
    source, target = folders
    (source / "data").mkdir()
    (source / "data/a.txt").write_text("nested")
    (target / "data").write_text("existing file")
    gateway._import_workspace_files(str(source), str(target))
    assert (target / "data").read_text() == "existing file"
    assert (target / "data (1)/a.txt").read_text() == "nested"
    assert gateway._resolve_imported_workspace_path(target, source / "data/a.txt") == target / "data (1)/a.txt"
    assert gateway._resolve_imported_workspace_path(target, source / "data/new.txt") == target / "data (1)/new.txt"


def test_import_checks_quota_and_keeps_original_file_on_failure(folders, monkeypatch):
    source, target = folders
    (source / "large.bin").write_bytes(b"x" * 20)
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_SCOPE", "projects")
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "10")
    with pytest.raises(HTTPException) as error:
        gateway._import_workspace_files(str(source), str(target))
    assert error.value.status_code == 413
    assert (source / "large.bin").read_bytes() == b"x" * 20
    assert not (target / "large.bin").exists()
    monkeypatch.setenv("AGENT_WORKSPACE_QUOTA_BYTES", "0")
    gateway._import_workspace_files(str(source), str(target))
    assert (target / "large.bin").read_bytes() == b"x" * 20


def test_import_rejects_overlapping_roots_and_root_symlinks(folders):
    source, target = folders
    with pytest.raises(HTTPException):
        gateway._import_workspace_files(str(source), str(source / "nested"))
    alias = source.parent / "alias"
    alias.symlink_to(source, target_is_directory=True)
    with pytest.raises(HTTPException) as error:
        gateway._import_workspace_files(str(alias), str(target))
    assert error.value.status_code == 403


def test_private_paths_are_not_aliases_and_symlinks_are_not_imported(folders):
    source, target = folders
    (source / "file.txt").write_text("normal")
    (source / "shortcut").symlink_to(source / "file.txt")
    gateway._import_workspace_files(str(source), str(target))
    assert not (target / "shortcut").exists()
    with pytest.raises(HTTPException):
        gateway._executor_path({"cwd": str(target), "sandbox_mode": "workspace-write"}, str(source / ".wangh-runtime/private"))


def test_empty_legacy_root_registers_canonical_destination_for_new_files(folders):
    source, target = folders
    source.rmdir()
    gateway._import_workspace_files(str(source), str(target))
    assert gateway._resolve_imported_workspace_path(target, source / "new.txt") == target / "new.txt"


def test_canonical_paths_do_not_scan_import_receipts(folders, monkeypatch):
    source, target = folders
    (source / "file.txt").write_text("original")
    gateway._import_workspace_files(str(source), str(target))

    def refused(*_args, **_kwargs):
        raise AssertionError("Canonical operations must not scan receipts")

    monkeypatch.setattr(gateway, "_read_import_receipt", refused)
    assert gateway._executor_path({"cwd": str(target)}, "file.txt") == target / "file.txt"


@pytest.mark.parametrize("destination", ["../outside", "/tmp/outside", ".wangh/source.json", "nested/../outside"])
def test_legacy_resolution_rejects_malformed_receipt_destinations(folders, destination):
    source, target = folders
    (source / "file.txt").write_text("original")
    gateway._import_workspace_files(str(source), str(target))
    receipt = gateway._import_entry_receipt(gateway._import_receipt_directory(target, source), "file.txt")
    gateway._write_import_receipt(receipt, {"state": "completed", "type": "file", "destination": destination})
    with pytest.raises(HTTPException) as invalid:
        gateway._resolve_imported_workspace_path(target, source / "file.txt")
    assert invalid.value.status_code == 409


@pytest.mark.parametrize("temporary", ["../outside.txt", "/tmp/outside.txt", "keep.txt", "nested/.file.txt." + "a" * 32 + ".import"])
def test_retry_does_not_delete_arbitrary_paths_from_pending_receipts(folders, temporary):
    source, target = folders
    (source / "file.txt").write_text("original")
    (target / "keep.txt").write_text("keep")
    receipts = gateway._import_receipt_directory(target, source)
    gateway._write_import_receipt(receipts / "source.json", {"source": str(source), "completed": False})
    gateway._write_import_receipt(gateway._import_entry_receipt(receipts, "file.txt"), {
        "state": "pending", "type": "file", "temporary": temporary})
    with pytest.raises(HTTPException) as invalid:
        gateway._import_workspace_files(str(source), str(target))
    assert invalid.value.status_code == 409
    assert (target / "keep.txt").read_text() == "keep"
    assert (source / "file.txt").read_text() == "original"


def test_invalid_json_and_symlink_receipts_fail_without_reading_outside_metadata(folders):
    source, target = folders
    receipts = gateway._import_receipt_directory(target, source)
    receipts.mkdir(parents=True)
    record = receipts / "source.json"
    record.write_text("{invalid")
    with pytest.raises(HTTPException) as invalid:
        gateway._import_workspace_files(str(source), str(target))
    assert invalid.value.status_code == 409
    record.unlink()
    outside = target / "project.json"
    outside.write_text('{"source":"unchanged"}')
    record.symlink_to(outside)
    with pytest.raises(HTTPException) as invalid:
        gateway._import_workspace_files(str(source), str(target))
    assert invalid.value.status_code == 409
    assert outside.read_text() == '{"source":"unchanged"}'
