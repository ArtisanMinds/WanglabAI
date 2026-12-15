import importlib.util
import json
import os
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path

import pytest


def test_executor_entrypoint_uses_asyncio_for_inherited_control_channel(tmp_path):
    source = Path(__file__).parents[1] / "executor-entrypoint.sh"
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    terminal = binaries / "open-terminal-entrypoint.sh"
    terminal.write_text("#!/bin/sh\nexec sleep 30\n")
    terminal.chmod(0o755)
    capture = tmp_path / "gateway-launch.json"
    uvicorn = binaries / "uvicorn"
    uvicorn.write_text(
        "#!/usr/bin/env python3\n"
        "import json,os,sys\n"
        "from pathlib import Path\n"
        "Path(os.environ['WANGLAB_TEST_GATEWAY_CAPTURE']).write_text(json.dumps({"
        "'args':sys.argv[1:],'mode':os.environ['AGENT_GATEWAY_MODE']}))\n"
    )
    uvicorn.chmod(0o755)
    script = tmp_path / "executor-entrypoint.sh"
    script.write_text(
        source.read_text().replace("/app/open-terminal-entrypoint.sh", str(terminal))
        .replace("cd /opt/wangh", f"cd {runtime}")
    )
    environment = {
        **os.environ,
        "PATH": f"{binaries}:{os.environ['PATH']}",
        "AGENT_WORKSPACE": str(tmp_path / "workspace"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "WANGLAB_BROWSER_EGRESS_PROXY": "false",
        "WANGLAB_TEST_GATEWAY_CAPTURE": str(capture),
    }
    result = subprocess.run(["bash", str(script)], env=environment, capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr.decode()
    launched = json.loads(capture.read_text())
    assert launched["mode"] == "executor"
    assert launched["args"][0] == "gateway:app"
    loop_index = launched["args"].index("--loop")
    assert launched["args"][loop_index + 1] == "asyncio"


@pytest.fixture
def runner():
    path = Path(__file__).parents[2] / "open-terminal/open_terminal/utils/runner.py"
    spec = importlib.util.spec_from_file_location("terminal_runner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_terminal_child_does_not_inherit_service_credentials(runner, monkeypatch):
    for key in (
        "OPEN_TERMINAL_API_KEY",
        "AGENT_RUNTIME_SECRET",
        "TEST_TOKEN",
        "test_password",
    ):
        monkeypatch.setenv(key, "private-service-value")
    monkeypatch.setenv("TERM", "xterm-256color")
    environment = runner.subprocess_environment()
    assert "private-service-value" not in environment.values()
    assert environment["TERM"] == "xterm-256color"
    assert environment["PATH"] == os.environ["PATH"]


def test_terminal_uses_dsh_workspace_write_mounts(runner, tmp_path):
    root = tmp_path / "workspaces"
    project = root / "project"
    project.mkdir(parents=True)
    argv = runner.workspace_terminal_command(["/bin/bash"], str(project), str(root))
    assert argv[0] == "/usr/bin/bwrap"
    assert argv[-2:] == ["--", "/bin/bash"]
    assert argv[1:-2] == [
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--unshare-pid",
        "--proc",
        "/proc",
        "--die-with-parent",
        "--bind",
        "/tmp",
        "/tmp",
        "--tmpfs",
        str(root),
        "--dir",
        str(project),
        "--remount-ro",
        str(root),
        "--bind",
        str(project),
        str(project),
    ]


def test_terminal_rejects_shared_root_and_symlink_escape(runner, tmp_path):
    root = tmp_path / "workspaces"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    alias = root / "link"
    alias.symlink_to(outside, target_is_directory=True)
    for cwd in (root, outside, alias):
        with pytest.raises(PermissionError, match="selected workspace"):
            runner.workspace_terminal_command(["/bin/bash"], str(cwd), str(root))


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap is not installed")
@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
def test_terminal_modes_enforce_real_file_effects(runner, mode: str):
    # A home-based fixture keeps the outside path outside the writable /tmp mount.
    with TemporaryDirectory(prefix="wanglab-permission-", dir=Path.home()) as directory:
        root = Path(directory)
        project = root / "project"
        project.mkdir()
        sibling = root / "sibling"
        sibling.mkdir()
        private = sibling / "private.txt"
        private.write_text("private sibling data")
        link = project / "link"
        link.symlink_to(private)
        inside = project / "inside.txt"
        outside = root / "outside.txt"
        for target, allowed in (
            (private, mode == "danger-full-access"),
            (link, mode == "danger-full-access"),
        ):
            argv = runner.workspace_terminal_command(
                ["/bin/cat", str(target)], str(project), str(root), mode,
            )
            result = subprocess.run(argv, cwd=project, capture_output=True, timeout=5)
            assert (result.returncode == 0) is allowed, result.stderr.decode()
            assert (result.stdout == b"private sibling data") is allowed
        for target, allowed in (
            (inside, mode != "read-only"),
            (outside, mode == "danger-full-access"),
        ):
            argv = runner.workspace_terminal_command(
                ["/bin/sh", "-c", f"printf written > {shlex.quote(str(target))}"],
                str(project), str(root), mode,
            )
            result = subprocess.run(argv, cwd=project, capture_output=True, timeout=5)
            assert (result.returncode == 0) is allowed, result.stderr.decode()
            assert target.exists() is allowed
