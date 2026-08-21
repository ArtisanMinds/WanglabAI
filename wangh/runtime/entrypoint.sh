#!/usr/bin/env bash
set -Eeuo pipefail

export HOME="${HOME:-/home/user}"
export DSH_HOME="${DSH_HOME:-$HOME/.wangh}"
export AGENT_WORKSPACE="${AGENT_WORKSPACE:-$HOME/workspace}"
export OPEN_TERMINAL_FILE_BROWSER_ROOT="${OPEN_TERMINAL_FILE_BROWSER_ROOT:-$AGENT_WORKSPACE}"
export DSH_PERMISSION_MODE="${DSH_PERMISSION_MODE:-danger-full-access}"

ROLE="${WANGLAB_ROLE:-agent}"
case "$ROLE" in
    agent|executor|dsh-worker) ;;
    *)
        echo "WANGLAB_ROLE must be agent, executor, or dsh-worker" >&2
        exit 64
        ;;
esac
if [[ "$ROLE" == "dsh-worker" && -z "${AGENT_HARNESS_DSH_KEY:-}" ]]; then
    echo "AGENT_HARNESS_DSH_KEY is required for WANGLAB_ROLE=dsh-worker" >&2
    exit 78
fi

sudo install -d -m 0700 -o user -g user "$AGENT_WORKSPACE"
if [[ "$ROLE" != "executor" ]]; then
    sudo install -d -m 0700 -o user -g user "$DSH_HOME"
    /opt/wangh/prepare-dsh-modules.sh
fi

pids=()

shutdown() {
    trap - TERM INT EXIT
    if ((${#pids[@]})); then
        kill -TERM "${pids[@]}" 2>/dev/null || true
        wait "${pids[@]}" 2>/dev/null || true
    fi
}

trap shutdown TERM INT EXIT

if [[ "$ROLE" != "dsh-worker" ]]; then
    /app/open-terminal-entrypoint.sh run \
        --host 127.0.0.1 \
        --port 8001 \
        --cwd "$AGENT_WORKSPACE" &
    pids+=("$!")
fi

if [[ "$ROLE" != "executor" ]]; then
    (
        cd "$AGENT_WORKSPACE"
        exec dsh --profile web --patch /opt/wangh/wanglab.patch.yml \
            --host 127.0.0.1 \
            --port 8765
    ) &
    pids+=("$!")
fi

(
    cd /opt/wangh
    export AGENT_GATEWAY_MODE="$ROLE"
    exec uvicorn gateway:app \
        --host 0.0.0.0 \
        --port 8000 \
        --no-access-log \
        --log-level "${AGENT_GATEWAY_LOG_LEVEL:-warning}"
) &
pids+=("$!")

set +e
wait -n "${pids[@]}"
exit_code=$?
set -e
exit "$exit_code"
