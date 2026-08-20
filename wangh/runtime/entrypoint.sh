#!/usr/bin/env bash
set -Eeuo pipefail

export HOME="${HOME:-/home/user}"
export DSH_HOME="${DSH_HOME:-$HOME/.wangh}"
export AGENT_WORKSPACE="${AGENT_WORKSPACE:-$HOME/workspace}"
export OPEN_TERMINAL_FILE_BROWSER_ROOT="${OPEN_TERMINAL_FILE_BROWSER_ROOT:-$AGENT_WORKSPACE}"
export DSH_PERMISSION_MODE="${DSH_PERMISSION_MODE:-danger-full-access}"

sudo install -d -m 0700 -o user -g user "$DSH_HOME"
sudo install -d -m 0700 -o user -g user "$AGENT_WORKSPACE"

/opt/wangh/prepare-dsh-modules.sh

pids=()

shutdown() {
    trap - TERM INT EXIT
    if ((${#pids[@]})); then
        kill -TERM "${pids[@]}" 2>/dev/null || true
        wait "${pids[@]}" 2>/dev/null || true
    fi
}

trap shutdown TERM INT EXIT

/app/open-terminal-entrypoint.sh run \
    --host 127.0.0.1 \
    --port 8001 \
    --cwd "$AGENT_WORKSPACE" &
pids+=("$!")

(
    cd "$AGENT_WORKSPACE"
    exec dsh --profile web --patch /opt/wangh/wanglab.patch.yml \
        --host 127.0.0.1 \
        --port 8765
) &
pids+=("$!")

(
    cd /opt/wangh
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
