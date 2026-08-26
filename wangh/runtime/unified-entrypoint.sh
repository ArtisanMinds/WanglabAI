#!/usr/bin/env bash
set -Eeuo pipefail

# One image serves the WanglabAI control plane, the Terminals orchestrator,
# and isolated Harness executors. A role starts only the processes it owns. The
# `all` role co-locates WebUI and Terminals to remove an avoidable service hop;
# user executors are still separate containers with private workspace mounts,
# cgroups, and API keys. DSH workers are shared, always-hot services.
ROLE="${WANGLAB_ROLE:-webui}"

if [[ "$ROLE" == "agent" || "$ROLE" == "executor" || "$ROLE" == "dsh-worker" ]]; then
    export DSH_HOME="${DSH_HOME:-${HOME:-/home/user}/.wangh}"
    export DSH_AGENTS_HOME="${DSH_AGENTS_HOME:-$DSH_HOME/agents}"
    exec /app/dsh-entrypoint.sh "$@"
fi

if [[ "$ROLE" == "terminals" ]]; then
    export TERMINALS_HOST="${TERMINALS_HOST:-0.0.0.0}"
    export TERMINALS_PORT="${TERMINALS_PORT:-3000}"
    export TERMINALS_DATABASE_URL="${TERMINALS_DATABASE_URL:-sqlite+aiosqlite:////app/data/terminals.db}"
    export TERMINALS_ENABLE_UI="${TERMINALS_ENABLE_UI:-false}"
    mkdir -p /app/data

    # Accept either the image's implicit command or an explicit `serve`
    # command from Compose/run scripts. Remaining arguments are serve flags.
    if [[ "${1:-}" == "serve" ]]; then
        shift
    fi
    exec terminals serve "$@"
fi

if [[ "$ROLE" != "webui" && "$ROLE" != "all" ]]; then
    echo "WANGLAB_ROLE must be webui, all, terminals, agent, executor, or dsh-worker" >&2
    exit 64
fi

# `all` is the low-latency control-plane profile. It is intentionally launched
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
    local state_dir="${TERMINALS_AGENT_STATE_DIR:-$data_root/state}"
    local home_dir="$data_root/homes"
    local quota_scope="${TERMINALS_AGENT_QUOTA_SCOPE:-user-persistent}"
    local require_sata="${TERMINALS_AGENT_REQUIRE_SATA:-false}"
    local fs_type options quota_root mount_target expected_mount=""
    local -a quota_roots=("$workspace_dir")

    case "$quota_scope" in
        workspace) ;;
        user-persistent) quota_roots=("$home_dir" "$state_dir" "$workspace_dir") ;;
        *)
            echo "TERMINALS_AGENT_QUOTA_SCOPE must be workspace or user-persistent" >&2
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
        if [[ -z "$expected_mount" ]]; then
            expected_mount="$mount_target"
        elif [[ "$mount_target" != "$expected_mount" ]]; then
            echo "Agent persistent-data roots must share one XFS quota mount: $quota_root" >&2
            exit 78
        fi
    done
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

    # In the single-image low-latency profile Python dispatches runs locally.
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

if [[ "$ROLE" == "all" ]]; then
    if [[ "$(id -u)" != "0" ]]; then
        echo "WANGLAB_ROLE=all requires a root container for the Terminals Docker backend" >&2
        exit 77
    fi
    validate_agent_quota_mount
    export TERMINALS_HOST="${TERMINALS_HOST:-127.0.0.1}"
    export TERMINALS_PORT="${TERMINALS_PORT:-3000}"
    export TERMINALS_DATABASE_URL="${TERMINALS_DATABASE_URL:-sqlite+aiosqlite:////app/data/terminals.db}"
    export TERMINALS_ENABLE_UI="${TERMINALS_ENABLE_UI:-false}"
    # Keep the orchestrator internal. WebUI reaches it over loopback, while
    # the only host-published listener remains PORT (normally 9876 in staging).
    terminals serve --host "$TERMINALS_HOST" --port "$TERMINALS_PORT" &
    pids+=("$!")
fi

start_webui

wait -n "${pids[@]}"
exit $?
