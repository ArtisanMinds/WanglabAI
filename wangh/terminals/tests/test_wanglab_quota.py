"""Focused tests for the Wanglab XFS workspace-quota adapter."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest


_WANGH_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_WANGH_ROOT / "terminals"))
_SOURCE = _WANGH_ROOT / "runtime" / "terminals_backend.py"
_SPEC = importlib.util.spec_from_file_location("wanglab_terminals_backend", _SOURCE)
assert _SPEC and _SPEC.loader
backend = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backend)


def test_xfs_command_rejects_silent_nonzero_diagnostic(monkeypatch, tmp_path):
    class Result:
        returncode = 0
        stdout = ""
        stderr = "xfs_quota: cannot setup path for mount: No such device or address"

    monkeypatch.setattr(backend.subprocess, "run", lambda *args, **kwargs: Result())

    with pytest.raises(RuntimeError, match="No such device"):
        backend._run_xfs_command("/usr/sbin/xfs_quota", "state -p", tmp_path)


def test_xfs_command_ignores_recursive_special_file_warnings(monkeypatch, tmp_path):
    class Result:
        returncode = 0
        stdout = "quota configured"
        stderr = (
            "xfs_quota: skipping special file /workspace/.dsh/link-a\n"
            "xfs_quota: skipping special file /workspace/.dsh/link-b\n"
        )

    monkeypatch.setattr(backend.subprocess, "run", lambda *args, **kwargs: Result())

    assert (
        backend._run_xfs_command("/usr/sbin/xfs_quota", "project -s", tmp_path)
        == "quota configured"
    )


def test_project_id_verification_requires_exact_id(monkeypatch, tmp_path):
    class Result:
        returncode = 0
        stdout = "fsxattr.projid = 123"
        stderr = ""

    monkeypatch.setattr(backend.subprocess, "run", lambda *args, **kwargs: Result())

    with pytest.raises(RuntimeError, match="expected 456"):
        backend._verify_project_id("/usr/sbin/xfs_io", tmp_path, 456)


def test_project_limit_verification_rejects_unlimited_report(monkeypatch, tmp_path):
    class Result:
        returncode = 0
        stdout = (
            "Disk quotas for Project #456 (456)\n"
            "Filesystem              Blocks      Quota      Limit\n"
            "/dev/loop14                  0           0          0\n"
        )
        stderr = ""

    monkeypatch.setattr(backend.subprocess, "run", lambda *args, **kwargs: Result())

    with pytest.raises(RuntimeError, match="limit is too small"):
        backend._verify_project_limit(
            "/usr/sbin/xfs_quota", tmp_path, 456, 2 * 1024 * 1024
        )


def test_quota_mode_rejects_unknown_values(monkeypatch):
    monkeypatch.setenv("TERMINALS_AGENT_WORKSPACE_QUOTA_MODE", "maybe")

    with pytest.raises(RuntimeError, match="required, auto, off"):
        backend._workspace_quota_mode()


def test_agent_home_and_workspace_are_separate_sata_paths(monkeypatch, tmp_path):
    """The complete Agent HOME is persistent without sharing a bind root."""
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))

    home = backend._agent_home_path("user-a")
    workspace = backend._agent_workspace_path("user-a")

    assert home.parent == tmp_path / "homes"
    assert workspace.parent == tmp_path / "workspaces"
    assert home != workspace


def test_persistent_quota_scope_covers_home_and_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "user-persistent")

    home = backend._agent_home_path("user-a")
    workspace = backend._agent_workspace_path("user-a")

    assert backend._agent_quota_scope() == "user-persistent"
    assert backend._agent_quota_paths("user-a") == (home, workspace)


def test_default_quota_excludes_home_and_default_chats(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TERMINALS_AGENT_QUOTA_SCOPE", raising=False)
    assert backend._agent_quota_scope() == "projects"
    assert backend._agent_quota_paths("user-a") == (
        backend._agent_workspace_path("user-a") / ".projects",
        backend._agent_workspace_path("user-a") / ".folders",
    )


def test_workspace_quota_scope_remains_an_explicit_legacy_option(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "workspace")
    workspace = backend._agent_workspace_path("user-a")

    assert backend._agent_quota_paths("user-a") == (workspace,)


def test_quota_scope_rejects_unknown_values(monkeypatch):
    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "split")

    with pytest.raises(RuntimeError, match="workspace, user-persistent"):
        backend._agent_quota_scope()


def test_agent_quota_entrypoint_cannot_drop_home_or_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "user-persistent")
    monkeypatch.setattr(backend, "_prepare_agent_directory", lambda *_: None)
    calls = []
    expected = backend._WorkspaceQuotaState(
        project_id=456,
        quota_bytes=1024,
        hard_quota=True,
        scope="user-persistent",
    )
    monkeypatch.setattr(
        backend,
        "_apply_workspace_quota",
        lambda paths, user_id, quota_bytes: calls.append(
            (paths, user_id, quota_bytes)
        )
        or expected,
    )

    result = backend._apply_agent_quota("user-a", 1024)

    assert calls == [(backend._agent_quota_paths("user-a"), "user-a", 1024)]
    assert len(calls[0][0]) == 2
    assert result is expected


def test_persistent_quota_rejects_roots_on_different_mounts(monkeypatch, tmp_path):
    primary_mount = tmp_path / "primary"
    other_mount = tmp_path / "other"
    paths = (
        primary_mount / "homes" / "user-a",
        other_mount / "workspaces" / "user-a",
    )
    for path in paths:
        path.mkdir(parents=True)

    def mount_info(path):
        mount = other_mount if path == paths[1] else primary_mount
        return mount, "xfs", {"prjquota"}

    monkeypatch.setattr(backend, "_mount_info", mount_info)

    with pytest.raises(RuntimeError, match="not on the same XFS"):
        backend._apply_workspace_quota(paths, "user-a", 1024)


def test_apply_quota_assigns_one_project_to_every_persistent_root(
    monkeypatch, tmp_path
):
    mount = tmp_path / "pool"
    paths = tuple(mount / name / "user-a" for name in ("homes", "workspaces"))
    for path in paths:
        path.mkdir(parents=True)

    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "user-persistent")
    monkeypatch.setattr(
        backend, "_mount_info", lambda _path: (mount, "xfs", {"prjquota"})
    )
    monkeypatch.setattr(
        backend,
        "_find_xfs_tool",
        lambda name: f"/usr/sbin/{name}",
    )
    monkeypatch.setattr(backend, "_has_effective_capability", lambda _cap: True)
    monkeypatch.setattr(backend, "_agent_project_id", lambda _user_id: 456)
    commands = []
    verified_paths = []
    verified_limits = []
    monkeypatch.setattr(
        backend,
        "_run_xfs_command",
        lambda binary, command, target: commands.append((binary, command, target)) or "",
    )
    monkeypatch.setattr(
        backend,
        "_verify_project_id",
        lambda binary, path, project_id: verified_paths.append(
            (binary, path, project_id)
        ),
    )
    monkeypatch.setattr(
        backend,
        "_verify_project_limit",
        lambda binary, target, project_id, quota_bytes: verified_limits.append(
            (binary, target, project_id, quota_bytes)
        ),
    )

    result = backend._apply_workspace_quota(paths, "user-a", 2 * 1024**3)

    project_commands = [command for _binary, command, _target in commands[:-1]]
    assert project_commands == [
        f"project -s -p {path} 456" for path in paths
    ]
    assert commands[-1][1] == (
        f"limit -p bsoft={2 * 1024**3} bhard={2 * 1024**3} 456"
    )
    assert [item[1] for item in verified_paths] == list(paths)
    assert verified_limits == [
        ("/usr/sbin/xfs_quota", mount, 456, 2 * 1024**3)
    ]
    assert result.project_id == 456
    assert result.hard_quota is True
    assert result.scope == "user-persistent"


def test_projects_quota_reassigns_legacy_defaults_and_retains_recycled_files(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "projects")
    home = backend._agent_home_path("user-a")
    workspace = backend._agent_workspace_path("user-a")
    projects = workspace / ".projects"
    folders = workspace / ".folders"
    home.mkdir(parents=True)
    projects.mkdir(parents=True)
    folders.mkdir()
    (home / "notes.txt").write_text("keep home")
    trash = workspace / ".wangh-trash" / ("a" * 32)
    trash.mkdir(parents=True)
    (trash / "payload").write_text("keep recycled")
    (trash / "metadata.json").write_text(json.dumps({"original_path": ".folders/notes/report.txt"}))
    commands = []
    monkeypatch.setattr(backend, "_mount_info", lambda _: (tmp_path, "xfs", {"prjquota"}))
    monkeypatch.setattr(backend, "_find_xfs_tool", lambda name: name)
    monkeypatch.setattr(backend, "_has_effective_capability", lambda _: True)
    monkeypatch.setattr(backend, "_agent_project_id", lambda _: 456)
    monkeypatch.setattr(backend, "_read_project_id", lambda *_: 456)
    monkeypatch.setattr(backend, "_verify_project_id", lambda *_: None)
    monkeypatch.setattr(backend, "_verify_project_limit", lambda *_: None)
    monkeypatch.setattr(backend, "_run_xfs_command", lambda tool, command, mount: commands.append(command) or "")

    state = backend._apply_workspace_quota((projects, folders), "user-a", 1024)

    assert commands[:2] == [f"project -C -p {path} 456" for path in (home, workspace)]
    assert f"project -s -p {projects} 456" in commands
    assert f"project -s -p {folders} 456" in commands
    assert f"project -s -p {trash} 456" in commands
    assert (home / "notes.txt").read_text() == "keep home"
    assert (trash / "payload").read_text() == "keep recycled"
    assert state.scope == "projects"


def test_existing_named_directories_receive_four_gib_on_quota_reapply(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "projects")
    monkeypatch.setattr(backend, "_mount_info", lambda _: (tmp_path, "xfs", {"prjquota"}))
    monkeypatch.setattr(backend, "_find_xfs_tool", lambda name: name)
    monkeypatch.setattr(backend, "_has_effective_capability", lambda _: True)
    monkeypatch.setattr(backend, "_agent_project_id", lambda _: 456)
    monkeypatch.setattr(backend, "_read_project_id", lambda *_: 0)
    monkeypatch.setattr(backend, "_verify_project_id", lambda *_: None)
    monkeypatch.setattr(backend, "_prepare_agent_directory", lambda path, *_: path.mkdir(parents=True, exist_ok=True))
    commands = []
    verified = []
    monkeypatch.setattr(backend, "_run_xfs_command", lambda _tool, command, _mount: commands.append(command) or "")
    monkeypatch.setattr(backend, "_verify_project_limit", lambda _tool, _mount, project_id, quota: verified.append((project_id, quota)))
    workspace = backend._agent_workspace_path("user-a")
    paths = backend._agent_quota_paths("user-a")
    for path in paths:
        path.mkdir(parents=True)
        (path / "report.txt").write_text("existing named data")
    private = workspace / ".wangh/chats/private"
    private.mkdir(parents=True)
    (private / "draft.txt").write_text("private data")

    before = backend._apply_agent_quota("user-a", 2 * 1024**3)
    after = backend._apply_agent_quota("user-a", 4 * 1024**3)

    assert before.project_id == after.project_id == 456
    assert after.hard_quota and after.scope == "projects"
    assert verified == [(456, 2 * 1024**3), (456, 4 * 1024**3)]
    assert commands[-1] == f"limit -p bsoft={4 * 1024**3} bhard={4 * 1024**3} 456"
    assert [command for command in commands if command.startswith("project -s")] == [
        f"project -s -p {path} 456" for _ in range(2) for path in paths
    ]
    assert (private / "draft.txt").read_text() == "private data"
    assert all((path / "report.txt").read_text() == "existing named data" for path in paths)
