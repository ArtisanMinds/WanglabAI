#!/usr/bin/env bash
set -Eeuo pipefail

export HOME="${HOME:-/home/user}"
export AGENT_WORKSPACE="${AGENT_WORKSPACE:-$HOME/workspace}"
export OPEN_TERMINAL_FILE_BROWSER_ROOT="${OPEN_TERMINAL_FILE_BROWSER_ROOT:-$AGENT_WORKSPACE}"
export OPEN_TERMINAL_WORKSPACE_TERMINAL=true

# Confined commands can write /tmp, while the account HOME remains read-only.
# Chromium's crash database and application caches must use those writable roots.
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-/tmp/wanglab-runtime/config}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-/tmp/wanglab-runtime/cache}"
mkdir -p -m 0700 "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME"

mkdir -p "$AGENT_WORKSPACE"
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
    cd /opt/wangh
    export AGENT_GATEWAY_MODE=executor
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
