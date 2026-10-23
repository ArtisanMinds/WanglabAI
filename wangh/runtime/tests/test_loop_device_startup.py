import os
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
ENTRYPOINT = ROOT / "wangh/runtime/unified-entrypoint.sh"
ACTIVE_QUOTAS = """User quota state on /fixture/quota (/dev/vdb)
  Accounting: OFF
  Enforcement: OFF
  Inode: N/A
Group quota state on /fixture/quota (/dev/vdb)
  Accounting: OFF
  Enforcement: OFF
  Inode: N/A
Project quota state on /fixture/quota (/dev/vdb)
  Accounting: ON
  Enforcement: ON
  Inode: #131 (63 blocks, 62 extents)
Blocks grace time: [7 days]
"""


@pytest.fixture
def startup(tmp_path):
    data_root = tmp_path / "agent-data"
    (data_root / "workspaces").mkdir(parents=True)
    source = ENTRYPOINT.read_text(encoding="utf-8")
    validation = source[source.index("validate_agent_quota_mount() {"):source.index("\npids=()")]
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    commands = {
        "findmnt": """case "${@: -1}" in
  FSTYPE) echo "${WANGLAB_TEST_FSTYPE:-xfs}" ;;
  OPTIONS) echo rw,pquota ;;
  TARGET) echo /fixture/quota ;;
  SOURCE,MAJ:MIN) echo "$WANGLAB_TEST_DEVICE" ;;
esac
""",
        "mknod": """printf '%s\\n' "$@" > "$WANGLAB_TEST_MKNOD_ARGS"
exit 1
""",
        "xfs_quota": """printf '%s\\n' "$@" > "$WANGLAB_TEST_QUOTA_ARGS"
printf '%s\\n' "$WANGLAB_TEST_QUOTA_STATE"
exit "${WANGLAB_TEST_QUOTA_EXIT:-0}"
""",
    }
    for name, body in commands.items():
        executable = fake_bin / name
        executable.write_text("#!/bin/bash\n" + body, encoding="utf-8")
        executable.chmod(0o755)
    node_record = tmp_path / "mknod-args"
    quota_record = tmp_path / "quota-args"

    def run(**overrides):
        environment = {
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "TERMINALS_AGENT_DATA_DIR": str(data_root),
            "TERMINALS_AGENT_WORKSPACE_DIR": str(data_root / "workspaces"),
            "TERMINALS_AGENT_WORKSPACE_QUOTA_MODE": "required",
            "TERMINALS_AGENT_QUOTA_SCOPE": "projects",
            "TERMINALS_AGENT_REQUIRE_SATA": "false",
            "WANGLAB_TEST_MKNOD_ARGS": str(node_record),
            "WANGLAB_TEST_QUOTA_ARGS": str(quota_record),
            "WANGLAB_TEST_QUOTA_STATE": ACTIVE_QUOTAS,
            "WANGLAB_TEST_DEVICE": "/dev/vdb 252:16",
            **overrides,
        }
        result = subprocess.run(
            ["bash", "-Eeuo", "pipefail", "-s"],
            input=validation + "\nvalidate_agent_quota_mount\n",
            env=environment, capture_output=True, text=True, check=False,
        )
        return result, node_record, quota_record

    return run


def test_active_project_quota_allows_startup_even_when_user_and_group_quotas_are_off(startup):
    result, node_record, quota_record = startup()
    assert result.returncode == 0, result.stderr
    assert not node_record.exists()
    assert quota_record.read_text(encoding="utf-8").splitlines() == ["-x", "-c", "state", "/fixture/quota"]


@pytest.mark.parametrize("state", [
    ACTIVE_QUOTAS.replace("Accounting: ON", "Accounting: OFF"),
    ACTIVE_QUOTAS.replace("Enforcement: ON", "Enforcement: OFF"),
    ACTIVE_QUOTAS.split("Project quota state")[0],
])
def test_disabled_or_missing_project_quota_fails_startup(startup, state):
    result, node_record, _quota_record = startup(WANGLAB_TEST_QUOTA_STATE=state)
    assert result.returncode == 78
    assert "Agent project quotas are not active" in result.stderr
    assert not node_record.exists()


def test_quota_inspection_failure_does_not_accept_misleading_stdout(startup):
    result, _node_record, _quota_record = startup(WANGLAB_TEST_QUOTA_EXIT="1")
    assert result.returncode == 78
    assert "Unable to inspect Agent project quotas" in result.stderr


def test_missing_mounted_loop_node_attempts_exact_device_and_fails_closed(startup):
    result, node_record, quota_record = startup(
        WANGLAB_TEST_DEVICE="/dev/loop231[/srv/agent-data/workspaces] 7:231",
    )
    assert result.returncode == 78
    assert "Unable to expose the mounted Agent quota loop device: /dev/loop231" in result.stderr
    assert node_record.read_text(encoding="utf-8").splitlines() == [
        "-m", "0660", "/dev/loop231", "b", "7", "231",
    ]
    assert not quota_record.exists()


@pytest.mark.parametrize("device", ["/dev/loop231 8:231", "/dev/loop231 7:230", "/dev/loop231 invalid"])
def test_mismatched_loop_device_does_not_create_a_node(startup, device):
    result, node_record, quota_record = startup(WANGLAB_TEST_DEVICE=device)
    assert result.returncode == 78
    assert not node_record.exists()
    assert not quota_record.exists()
