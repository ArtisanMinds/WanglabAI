"""Focused tests for the Wanglab XFS workspace-quota adapter."""

import importlib.util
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
    state, workspace = backend._agent_paths("user-a")

    assert home.parent == tmp_path / "homes"
    assert state.parent == tmp_path / "state"
    assert workspace.parent == tmp_path / "workspaces"
    assert home != state
    assert home != workspace


def test_persistent_quota_scope_covers_home_state_and_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TERMINALS_AGENT_QUOTA_SCOPE", raising=False)

    home = backend._agent_home_path("user-a")
    state, workspace = backend._agent_paths("user-a")

    assert backend._agent_quota_scope() == "user-persistent"
    assert backend._agent_quota_paths("user-a") == (home, state, workspace)


def test_workspace_quota_scope_remains_an_explicit_legacy_option(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "workspace")
    _state, workspace = backend._agent_paths("user-a")

    assert backend._agent_quota_paths("user-a") == (workspace,)


def test_quota_scope_rejects_unknown_values(monkeypatch):
    monkeypatch.setenv("TERMINALS_AGENT_QUOTA_SCOPE", "split")

    with pytest.raises(RuntimeError, match="workspace, user-persistent"):
        backend._agent_quota_scope()


def test_agent_quota_entrypoint_cannot_drop_home_or_state(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TERMINALS_AGENT_QUOTA_SCOPE", raising=False)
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
    assert len(calls[0][0]) == 3
    assert result is expected


def test_persistent_quota_rejects_roots_on_different_mounts(monkeypatch, tmp_path):
    primary_mount = tmp_path / "primary"
    other_mount = tmp_path / "other"
    paths = (
        primary_mount / "homes" / "user-a",
        other_mount / "state" / "user-a",
        primary_mount / "workspaces" / "user-a",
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
    paths = tuple(mount / name / "user-a" for name in ("homes", "state", "workspaces"))
    for path in paths:
        path.mkdir(parents=True)

    monkeypatch.delenv("TERMINALS_AGENT_QUOTA_SCOPE", raising=False)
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
