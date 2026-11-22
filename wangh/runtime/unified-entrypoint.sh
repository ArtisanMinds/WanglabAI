#!/usr/bin/env bash
set -Eeuo pipefail

# This image owns only the WanglabAI control plane and Terminals orchestrator.
# DSH workers and user executors have dedicated images and entrypoints.
ROLE="${WANGLAB_ROLE:-webui}"

if [[ "$ROLE" == "terminals" ]]; then
    export TERMINALS_HOST="${TERMINALS_HOST:-0.0.0.0}"
    export TERMINALS_PORT="${TERMINALS_PORT:-3000}"
    export TERMINALS_DATABASE_URL="${TERMINALS_DATABASE_URL:-sqlite+aiosqlite:////app/data/terminals.db}"
    export TERMINALS_ENABLE_UI="${TERMINALS_ENABLE_UI:-false}"
    # Executor idle lifetime, owned by OpenWebUI (its Agent policy carries the
    # same value); it is never shorter than the 15-minute DSH session default.
    export TERMINALS_IDLE_TIMEOUT_MINUTES="${TERMINALS_IDLE_TIMEOUT_MINUTES:-${AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES:-30}}"
    mkdir -p /app/data

    # Accept either the image's implicit command or an explicit `serve`
    # command from Compose/run scripts. Remaining arguments are serve flags.
    if [[ "${1:-}" == "serve" ]]; then
        shift
    fi
    exec terminals serve "$@"
fi

if [[ "$ROLE" != "webui" && "$ROLE" != "control-plane" ]]; then
    echo "WANGLAB_ROLE must be webui, control-plane, or terminals" >&2
    exit 64
fi

# `control-plane` is the low-latency combined profile. It is launched
# as root so the Docker backend can create isolated Agent containers and apply
# XFS project quotas. The WebUI and worker processes are dropped to `user`.
run_as_app_user() {
    if [[ "$(id -u)" == "0" ]]; then
        setpriv --reuid=user --regid=user --init-groups "$@"
    else
        "$@"
    fi
}

# Fail closed when the candidate's SATA mount is missing. Docker would
# otherwise create the same path on the root filesystem and silently bypass
# the intended XFS project-quota boundary.
validate_agent_quota_mount() {
    local mode="${TERMINALS_AGENT_WORKSPACE_QUOTA_MODE:-required}"
    [[ "$mode" == "required" ]] || return 0

    local data_root="${TERMINALS_AGENT_DATA_DIR:-${TERMINALS_DOCKER_DATA_DIR:-/app/data/agent-data}}"
    local workspace_dir="${TERMINALS_AGENT_WORKSPACE_DIR:-$data_root/workspaces}"
    local home_dir="$data_root/homes"
    local quota_scope="${TERMINALS_AGENT_QUOTA_SCOPE:-projects}"
    local require_sata="${TERMINALS_AGENT_REQUIRE_SATA:-false}"
    local fs_type options quota_root mount_target expected_mount=""
    local -a quota_roots=("$workspace_dir")

    case "$quota_scope" in
        projects|workspace) ;;
        user-persistent) quota_roots=("$home_dir" "$workspace_dir") ;;
        *)
            echo "TERMINALS_AGENT_QUOTA_SCOPE must be projects, workspace or user-persistent" >&2
            exit 78
            ;;
    esac

    if ! command -v findmnt >/dev/null 2>&1; then
        echo "findmnt is required to validate the Agent persistent-data quota mount" >&2
        exit 78
    fi

    for quota_root in "${quota_roots[@]}"; do
        if [[ "$require_sata" =~ ^([Tt]rue|1|[Yy]es)$ ]] \
            && [[ "$quota_root" != /home/SATA/* ]]; then
            echo "Agent persistent data must be under /home/SATA when SATA enforcement is enabled: $quota_root" >&2
            exit 78
        fi
        if [[ ! -d "$quota_root" ]]; then
            echo "Agent persistent-data quota root is missing: $quota_root" >&2
            exit 78
        fi
        fs_type="$(findmnt -n -T "$quota_root" -o FSTYPE 2>/dev/null || true)"
        options="$(findmnt -n -T "$quota_root" -o OPTIONS 2>/dev/null || true)"
        mount_target="$(findmnt -n -T "$quota_root" -o TARGET 2>/dev/null || true)"
        if [[ "$fs_type" != "xfs" ]] \
            || [[ ",$options," != *,pquota,* && ",$options," != *,prjquota,* ]]; then
            echo "Agent persistent data requires an XFS project-quota mount: $quota_root (fstype=${fs_type:-unknown}, options=${options:-unknown})" >&2
            exit 78
        fi

        # A loop-backed XFS pool can receive a different /dev/loopN after a
        # host reboot. Docker's static `devices: /dev/loopN` entry then exposes
        # the previous node, and xfs_quota fails with ENXIO even though the
        # correct filesystem is mounted. Materialize only the block node
        # named by this exact mount's kernel MAJ:MIN before starting services.
        local source="" device_number="" major="" minor="" source_loop="" expected_device="" actual_device="" disk_gid=""
        read -r source device_number < <(
            findmnt -n -T "$quota_root" -o SOURCE,MAJ:MIN 2>/dev/null || true
        )
        if [[ "$source" =~ ^(/dev/loop([0-9]+))(\[[^]]*\])?$ ]]; then
            source="${BASH_REMATCH[1]}"
            source_loop="${BASH_REMATCH[2]}"
            if [[ ! "$device_number" =~ ^([0-9]+):([0-9]+)$ ]]; then
                echo "Unable to identify the mounted loop device for Agent quota root: $quota_root" >&2
                exit 78
            fi
            major="${BASH_REMATCH[1]}"
            minor="${BASH_REMATCH[2]}"
            if ((10#$major != 7 || 10#$minor != 10#$source_loop)); then
                echo "Unexpected block device number for Agent quota mount: $source ($device_number)" >&2
                exit 78
            fi
            expected_device="$(printf '%x:%x' "$((10#$major))" "$((10#$minor))")"
            if [[ -L "$source" ]]; then
                echo "Agent quota loop device must not be a symbolic link: $source" >&2
                exit 78
            elif [[ -e "$source" ]]; then
                if [[ ! -b "$source" ]]; then
                    echo "Agent quota loop device is not a block device: $source" >&2
                    exit 78
                fi
                actual_device="$(stat -Lc '%t:%T' "$source" 2>/dev/null || true)"
                if [[ "$actual_device" != "$expected_device" ]]; then
                    echo "Agent quota loop device does not match the mounted filesystem: $source ($actual_device != $expected_device)" >&2
                    exit 78
                fi
            else
                if ! command -v mknod >/dev/null 2>&1; then
                    echo "mknod is required to expose the mounted Agent quota loop device: $source" >&2
                    exit 78
                fi
                if ! mknod -m 0660 "$source" b "$((10#$major))" "$((10#$minor))"; then
                    echo "Unable to expose the mounted Agent quota loop device: $source" >&2
                    exit 78
                fi
                disk_gid="$(getent group disk | cut -d: -f3 || true)"
                if [[ -n "$disk_gid" ]]; then
                    chgrp "$disk_gid" "$source" || {
                        echo "Unable to set the mounted Agent quota loop device group: $source" >&2
                        exit 78
                    }
                fi
                actual_device="$(stat -Lc '%t:%T' "$source" 2>/dev/null || true)"
                if [[ ! -b "$source" || "$actual_device" != "$expected_device" ]]; then
                    echo "Mounted Agent quota loop device verification failed: $source" >&2
                    exit 78
                fi
            fi
        fi
        if [[ -z "$expected_mount" ]]; then
            expected_mount="$mount_target"
        elif [[ "$mount_target" != "$expected_mount" ]]; then
            echo "Agent persistent-data roots must share one XFS quota mount: $quota_root" >&2
            exit 78
        fi
    done

    if ! command -v xfs_quota >/dev/null 2>&1; then
        echo "xfs_quota is required to verify the Agent project-quota mount" >&2
        exit 78
    fi
    local quota_state project_state
    quota_state="$(xfs_quota -x -c state "$expected_mount" 2>&1)" || {
        echo "Unable to inspect Agent project quotas on $expected_mount: $quota_state" >&2
        exit 78
    }
    project_state="$(printf '%s\n' "$quota_state" | awk '/Project quota state/{in_project=1} in_project{state=state " " $0} in_project && /Inode:/{print state; exit}')"
    if [[ "$project_state" != *"Accounting: ON"* || "$project_state" != *"Enforcement: ON"* ]]; then
        echo "Agent project quotas are not active on $expected_mount: ${project_state:-state unavailable}" >&2
        exit 78
    fi
}

pids=()
shutdown() {
    trap - TERM INT EXIT
    for pid in "${pids[@]}"; do
        kill -TERM "$pid" 2>/dev/null || true
    done
    for pid in "${pids[@]}"; do
        wait "$pid" 2>/dev/null || true
    done
}
trap shutdown TERM INT EXIT

start_webui() {
    export HOME="${HOME:-/home/user}"
    mkdir -p /app/backend/data
    if [[ "$(id -u)" == "0" ]]; then
        # The combined profile owns its application data separately from the
        # root-owned Terminals state directory.
        chown -R user:user /app/backend/data /app/build /app/agent-runtime 2>/dev/null || true
    fi

    echo "Running database migrations..."
    # The control-plane schema is part of the image contract.  In particular,
    # the DSH relay/worker expects the agent runtime tables to exist before it
    # starts accepting requests.  Run the migration command with the same
    # environment as the WebUI so a restored database is upgraded in place.
    run_as_app_user env ENABLE_DB_MIGRATIONS=True python3 -m open_webui.migrate

    if [[ "${WANGLAB_ENFORCE_NEW_API_CONFIG:-false}" =~ ^([Tt]rue|1|[Yy]es)$ ]]; then
        run_as_app_user env ENABLE_DB_MIGRATIONS=False python3 /app/ensure-provider-config.py
    fi

    local port="${PORT:-8080}"
    local host="${HOST:-0.0.0.0}"
    local workers="${UVICORN_WORKERS:-1}"
    run_as_app_user env ENABLE_DB_MIGRATIONS=False python3 -m uvicorn open_webui.main:app \
        --host "$host" --port "$port" --forwarded-allow-ips '*' \
        --workers "$workers" &
    pids+=("$!")

    # The combined control plane dispatches runs locally.
    # Keep the Node worker available by default for other deployments, but do
    # not start a second dispatcher when the candidate explicitly disables it.
    if [[ "${ENABLE_AGENT_RUNTIME:-true}" =~ ^([Tt]rue|1|[Yy]es)$ ]] \
        && [[ "${AGENT_RUNTIME_WORKER:-true}" =~ ^([Tt]rue|1|[Yy]es)$ ]] \
        && [[ -n "${AGENT_REDIS_URL:-${REDIS_URL:-${WEBSOCKET_REDIS_URL:-}}}" ]]; then
        run_as_app_user node /app/agent-runtime/src/index.js &
        pids+=("$!")
    fi
}

export HOME="${HOME:-/home/user}"
mkdir -p /app/backend/data /app/data

if [[ "$ROLE" == "control-plane" ]]; then
    if [[ "$(id -u)" != "0" ]]; then
        echo "WANGLAB_ROLE=control-plane requires a root container for the Terminals Docker backend" >&2
        exit 77
    fi
    validate_agent_quota_mount
    export TERMINALS_HOST="${TERMINALS_HOST:-127.0.0.1}"
    export TERMINALS_PORT="${TERMINALS_PORT:-3000}"
    export TERMINALS_DATABASE_URL="${TERMINALS_DATABASE_URL:-sqlite+aiosqlite:////app/data/terminals.db}"
    export TERMINALS_ENABLE_UI="${TERMINALS_ENABLE_UI:-false}"
    # Executor idle lifetime, owned by OpenWebUI (its Agent policy carries the
    # same value); it is never shorter than the 15-minute DSH session default.
    export TERMINALS_IDLE_TIMEOUT_MINUTES="${TERMINALS_IDLE_TIMEOUT_MINUTES:-${AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES:-30}}"
    # Keep the orchestrator internal. WebUI reaches it over loopback, while
    # the only host-published listener remains PORT (normally 9876 in staging).
    terminals serve --host "$TERMINALS_HOST" --port "$TERMINALS_PORT" &
    pids+=("$!")
fi

if [[ -n "${LIBRARY_TEX_BROKER_SOCKET:-}" ]]; then
    python3 /usr/local/libexec/wanglab-library-tex-broker.py &
    pids+=("$!")
fi

start_webui

wait -n "${pids[@]}"
exit $?
