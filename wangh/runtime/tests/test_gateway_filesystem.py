import base64
import hashlib
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from wangh.runtime import gateway


def test_native_attachment_batch_verifies_bytes_without_returning_content(executor_files):
    files = executor_files
    original = b"attached text"
    path = files.workspace / "paste (1).txt"
    path.write_bytes(original)
    ref = {"attachmentId": "sha256:" + hashlib.sha256(original).hexdigest(),
           "name": "paste.txt", "bytes": len(original)}
    body = {"action": "verifyAttachments", "files": [
        {**ref, "path": str(path), "root": "/untrusted-root"},
        {**ref, "attachmentId": "sha256:" + "0" * 64, "path": str(path)},
        {**ref, "bytes": len(original) + 1, "path": str(path)},
    ]}
    value = gateway._executor_fs_operation({**files.claims, "sandbox_mode": "read-only"}, body)
    assert value == {"attachment_paths": [{**ref, "path": str(path), "root": str(files.workspace)}]}
    assert path.read_bytes() == original


def test_attachment_hash_cache_rechecks_the_current_workspace_revision(executor_files, monkeypatch):
    files = executor_files
    path = files.workspace / "paste.txt"
    path.write_bytes(b"original")
    ref = {"attachmentId": "sha256:" + hashlib.sha256(b"original").hexdigest(),
           "name": path.name, "bytes": 8, "path": str(path)}
    body = {"action": "verifyAttachments", "files": [ref]}
    gateway._executor_attachment_digest.cache_clear()
    try:
        # Exercise the established revision cache without sleeping in the test.
        with monkeypatch.context() as clock:
            clock.setattr(gateway.time, "time_ns", lambda: 3_000_000_000 + max(
                path.stat().st_mtime_ns, path.stat().st_ctime_ns
            ))
            assert gateway._executor_fs_operation(files.claims, body)["attachment_paths"]
            cached = gateway._executor_attachment_digest.cache_info()
            assert gateway._executor_fs_operation(files.claims, body)["attachment_paths"]
            assert gateway._executor_attachment_digest.cache_info().hits == cached.hits + 1
        path.write_bytes(b"modified")
        assert gateway._executor_fs_operation(files.claims, body) == {"attachment_paths": []}
        path.unlink()
        assert gateway._executor_fs_operation(files.claims, body) == {"attachment_paths": []}
    finally:
        gateway._executor_attachment_digest.cache_clear()


def test_recent_attachment_rewrite_with_colliding_timestamps_never_uses_cached_digest(executor_files, monkeypatch):
    path = executor_files.workspace / "paste.txt"
    path.write_bytes(b"original")
    info = path.stat()
    version = gateway._executor_version(info)
    ref = {"attachmentId": "sha256:" + hashlib.sha256(b"original").hexdigest(),
           "name": path.name, "bytes": 8, "path": str(path)}
    body = {"action": "verifyAttachments", "files": [ref]}
    gateway._executor_attachment_digest.cache_clear()
    try:
        assert gateway._executor_attachment_digest(str(path), version) == ref["attachmentId"]
        path.write_bytes(b"modified")
        monkeypatch.setattr(gateway, "_executor_version", lambda _info: version)
        assert gateway._executor_fs_operation(executor_files.claims, body) == {"attachment_paths": []}
        assert gateway._executor_attachment_digest.cache_info().hits == 0
    finally:
        gateway._executor_attachment_digest.cache_clear()


@pytest.mark.parametrize("symlink", [False, True])
def test_attachment_verification_keeps_the_signed_executor_root(executor_files, symlink):
    files = executor_files
    path = files.private
    if symlink:
        path = files.workspace / "shortcut.txt"
        path.symlink_to(files.private)
    ref = {"attachmentId": "sha256:" + hashlib.sha256(files.private.read_bytes()).hexdigest(),
           "name": "shortcut.txt", "bytes": files.private.stat().st_size, "path": str(path),
           "root": str(files.private.parent)}
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(files.claims, {"action": "verifyAttachments", "files": [ref]})
    assert error.value.status_code == 403


@pytest.mark.parametrize("value", [None, [{}], [{"attachmentId": "bad", "name": "file", "bytes": 1}], [{}] * 65])
def test_attachment_verification_rejects_unbounded_or_invalid_references(executor_files, value):
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(executor_files.claims, {"action": "verifyAttachments", "files": value})
    assert error.value.detail["code"] == "FS_IO_ERROR"


@pytest.fixture
def executor_files(tmp_path: Path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    skills = tmp_path / "bundled-skills"
    reference = skills / "pdf" / "reference" / "guide.md"
    reference.parent.mkdir(parents=True)
    reference.write_text("Extract the requested PDF pages.")
    private = tmp_path / "private" / "record.txt"
    private.parent.mkdir()
    private.write_text("outside the selected workspace")
    monkeypatch.setattr(gateway, "BUNDLED_SKILLS_ROOT", skills)
    return SimpleNamespace(
        workspace=workspace,
        skills=skills,
        reference=reference,
        private=private,
        claims={"cwd": str(workspace)},
    )


@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
def test_executor_enforces_signed_file_permission_at_write(
    executor_files, monkeypatch, mode: str
):
    files = executor_files
    monkeypatch.setenv("AGENT_WORKSPACE", str(files.workspace))
    claims = {**files.claims, "sandbox_mode": mode}
    target = files.workspace / "result.txt"
    request = {
        "action": "writeText",
        "target": str(target),
        "content": "workspace output",
        "sandbox_mode": "danger-full-access",
    }
    if mode == "read-only":
        with pytest.raises(HTTPException) as error:
            gateway._executor_fs_operation(claims, request)
        assert error.value.detail["code"] == "FS_SANDBOX_DENIED"
        assert not target.exists()
    else:
        assert gateway._executor_fs_operation(claims, request)["operation"] == "create"
        assert target.read_text() == "workspace output"
    request["target"] = str(files.private)
    if mode == "danger-full-access":
        gateway._executor_fs_operation(claims, request)
        assert files.private.read_text() == "workspace output"
    else:
        with pytest.raises(HTTPException) as error:
            gateway._executor_fs_operation(claims, request)
        assert error.value.status_code == 403
        assert files.private.read_text() == "outside the selected workspace"
    request["target"] = str(files.reference)
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(claims, request)
    assert error.value.detail["code"] == "FS_SANDBOX_DENIED"
    assert files.reference.read_text() == "Extract the requested PDF pages."


def test_bundled_skill_resources_support_relative_cwd_and_reads(executor_files):
    files = executor_files
    resolved = gateway._executor_fs_operation(
        files.claims,
        {
            "action": "resolve",
            "path": "reference/guide.md",
            "cwd": str(files.skills / "pdf"),
        },
    )
    assert resolved["targetKey"] == str(files.reference)
    target = {"target": resolved["targetKey"]}
    info = gateway._executor_fs_operation(
        files.claims, {"action": "stat", **target}
    )["info"]
    assert info["type"] == "file"
    assert gateway._executor_fs_operation(
        files.claims, {"action": "readText", **target}
    )["content"] == files.reference.read_text()
    data = gateway._executor_fs_operation(
        files.claims, {"action": "readBytes", "maxBytes": 1024, **target}
    )["content"]
    assert base64.b64decode(data) == files.reference.read_bytes()
    assert gateway._executor_fs_operation(
        files.claims,
        {
            "action": "lstat",
            "path": "guide.md",
            "cwd": str(files.reference.parent),
        },
    )["info"]["type"] == "file"
    entries = gateway._executor_fs_operation(
        files.claims,
        {"action": "listDir", "target": str(files.reference.parent)},
    )["entries"]
    assert [entry["name"] for entry in entries] == ["guide.md"]


@pytest.mark.parametrize("action", ["writeText", "editText"])
@pytest.mark.parametrize("use_workspace_alias", [False, True])
def test_bundled_skill_resources_are_read_only(
    executor_files, action: str, use_workspace_alias: bool
):
    files = executor_files
    target = files.reference
    if use_workspace_alias:
        target = files.workspace / "guide.md"
        target.symlink_to(files.reference)
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(
            files.claims,
            {
                "action": action,
                "target": str(target),
                "content": "changed",
                "edit": {"oldString": "Extract", "newString": "Change"},
            },
        )
    assert error.value.status_code == 403
    assert error.value.detail["code"] == "FS_SANDBOX_DENIED"
    assert files.reference.read_text() == "Extract the requested PDF pages."


@pytest.mark.parametrize("use_link", [False, True])
@pytest.mark.parametrize("use_cwd", [False, True])
def test_skill_resource_paths_cannot_escape_readable_roots(
    executor_files, use_link: bool, use_cwd: bool
):
    files = executor_files
    directory = files.skills / ".." / "private"
    if use_link:
        directory = files.skills / "private-link"
        directory.symlink_to(files.private.parent, target_is_directory=True)
    request = (
        {"path": "record.txt", "cwd": str(directory)}
        if use_cwd
        else {"path": str(directory / "record.txt")}
    )
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(
            files.claims, {"action": "resolve", **request}
        )
    assert error.value.status_code == 403
    assert error.value.detail["code"] == "FS_SANDBOX_DENIED"


def test_skill_resource_links_are_checked_again_when_read(executor_files):
    files = executor_files
    alias = files.reference.parent / "alias.md"
    alias.symlink_to(files.reference)
    target = gateway._executor_fs_operation(
        files.claims, {"action": "resolve", "path": str(alias)}
    )
    assert target["targetKey"] == str(files.reference)
    alias.unlink()
    alias.symlink_to(files.private)
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(
            files.claims, {"action": "readText", "target": str(alias)}
        )
    assert error.value.status_code == 403
    entries = gateway._executor_fs_operation(
        files.claims,
        {"action": "listDir", "target": str(files.reference.parent)},
    )["entries"]
    assert [entry["name"] for entry in entries] == ["guide.md"]


def test_resource_cwd_does_not_authorize_workspace_writes(executor_files):
    files = executor_files
    with pytest.raises(HTTPException) as error:
        gateway._executor_path(
            files.claims, "new.txt", cwd=str(files.reference.parent)
        )
    assert error.value.status_code == 403
    assert not (files.reference.parent / "new.txt").exists()


@pytest.mark.parametrize(
    "owner",
    ["session-a", "parent/child:worker.1", "parent%2Fchild", "../outside", ".."],
)
def test_spill_text_accepts_opaque_session_ids_inside_workspace(
    executor_files, owner: str
):
    files = executor_files
    content = "Invoice: \u5408\u8ba1 125.00\n"
    saved = gateway._executor_fs_operation(
        files.claims,
        {
            "action": "spillText",
            "ownerSessionId": owner,
            "suggestedName": "../../invoices.txt",
            "content": content,
        },
    )
    path = Path(saved["path"])
    assert path.parent.parent == files.workspace / ".wangh-runtime" / "spill"
    assert saved["bytes"] == len(content.encode("utf-8"))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    resolved = gateway._executor_fs_operation(
        files.claims, {"action": "resolve", "path": saved["path"]}
    )
    assert gateway._executor_fs_operation(
        files.claims,
        {"action": "readText", "target": resolved["targetKey"]},
    )["content"] == content


def test_spills_do_not_collide_or_overwrite_existing_output(executor_files):
    files = executor_files
    saved = [
        gateway._executor_fs_operation(
            files.claims,
            {
                "action": "spillText",
                "ownerSessionId": owner,
                "suggestedName": "output.txt",
                "content": content,
            },
        )
        for owner, content in (
            ("parent/child", "first"),
            ("parent%2Fchild", "second"),
            ("parent/child", "third"),
        )
    ]
    paths = [Path(item["path"]) for item in saved]
    assert paths[0].parent != paths[1].parent
    assert paths[0].parent == paths[2].parent
    assert len(set(paths)) == 3
    assert [path.read_text() for path in paths] == ["first", "second", "third"]


@pytest.mark.parametrize("target", ["private", "skills"])
def test_spill_text_rejects_a_symlink_outside_workspace(executor_files, target: str):
    files = executor_files
    destination = files.private.parent if target == "private" else files.skills
    (files.workspace / ".wangh-runtime").symlink_to(
        destination, target_is_directory=True
    )
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(
            files.claims,
            {
                "action": "spillText",
                "ownerSessionId": "session-a",
                "content": "must stay in workspace",
            },
        )
    assert error.value.status_code == 403
    assert not (destination / "spill").exists()


@pytest.mark.parametrize("first_action", ["writeText", "editText"])
@pytest.mark.parametrize("second_action", ["writeText", "editText"])
def test_concurrent_mutations_reject_stale_version(
    tmp_path: Path, monkeypatch, first_action: str, second_action: str
):
    target = tmp_path / "file.txt"
    target.write_text("original")
    alias = tmp_path / "alias.txt"
    alias.symlink_to(target)
    claims = {"cwd": str(tmp_path)}
    version = gateway._executor_info(target)["version"]
    publishing = threading.Event()
    release = threading.Event()
    second_started = threading.Event()
    atomic_write = gateway._executor_atomic_write

    def delayed_write(path, content, *, create_only):
        if content == "first":
            publishing.set()
            assert release.wait(5)
        return atomic_write(path, content, create_only=create_only)

    monkeypatch.setattr(gateway, "_executor_atomic_write", delayed_write)

    def mutate(action, path, content):
        return gateway._executor_fs_operation(
            claims,
            {
                "action": action,
                "target": str(path),
                "content": content,
                "edit": {"oldString": "original", "newString": content},
                "expected": {"kind": "replaceIfVersion", "version": version},
            },
        )

    def second_mutation():
        second_started.set()
        return mutate(second_action, alias, "second")

    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(mutate, first_action, target, "first")
        try:
            assert publishing.wait(5)
            second = pool.submit(second_mutation)
            assert second_started.wait(5)
            independent = pool.submit(
                gateway._executor_fs_operation,
                claims,
                {
                    "action": "writeText",
                    "target": "other.txt",
                    "content": "independent",
                },
            )
            assert independent.result(timeout=5)["operation"] == "create"
            assert not second.done()
        finally:
            release.set()
        assert first.result(timeout=5)["after"] == "first"
        with pytest.raises(HTTPException) as error:
            second.result(timeout=5)
        assert error.value.status_code == 409
        assert error.value.detail["code"] == "FS_STALE_VERSION"
    assert target.read_text() == "first"
    assert not gateway._executor_file_locks


def test_failed_mutation_releases_target_for_retry(tmp_path: Path, monkeypatch):
    claims = {"cwd": str(tmp_path)}
    atomic_write = gateway._executor_atomic_write

    def fail_write(*_args, **_kwargs):
        raise OSError("write failed")

    monkeypatch.setattr(gateway, "_executor_atomic_write", fail_write)
    request = {"action": "writeText", "target": "retry.txt", "content": "retried"}
    with pytest.raises(OSError, match="write failed"):
        gateway._executor_fs_operation(claims, request)
    monkeypatch.setattr(gateway, "_executor_atomic_write", atomic_write)
    assert gateway._executor_fs_operation(claims, request)["operation"] == "create"
    assert (tmp_path / "retry.txt").read_text() == "retried"
    assert not gateway._executor_file_locks
