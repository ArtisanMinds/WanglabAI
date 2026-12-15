#!/usr/bin/env bash
set -Eeuo pipefail

export HOME="${HOME:-/home/user}"
export AGENT_WORKSPACE="${AGENT_WORKSPACE:-$HOME/workspace}"
export OPEN_TERMINAL_FILE_BROWSER_ROOT="${OPEN_TERMINAL_FILE_BROWSER_ROOT:-$AGENT_WORKSPACE}"
export OPEN_TERMINAL_WORKSPACE_TERMINAL=true
# HOME is persistent and writable by full-access commands; a config.toml there
# must not be able to reconfigure the executor's own server.
export OPEN_TERMINAL_ISOLATED=true
# Embedded Browser uses OpenTerminal's per-user sessions and resource proxy.
# The model's Chromium traffic remains pinned to the egress proxy.
export OPEN_TERMINAL_ENABLE_DESKTOP="${OPEN_TERMINAL_ENABLE_DESKTOP:-false}"
export OPEN_TERMINAL_ENABLE_BROWSER="${OPEN_TERMINAL_ENABLE_BROWSER:-true}"
# Running /execute background processes follow the gateway's per-user cap.
export OPEN_TERMINAL_MAX_PROCESSES="${OPEN_TERMINAL_MAX_PROCESSES:-${AGENT_EXECUTOR_MAX_PROCESSES:-8}}"

# Confined commands can write /tmp, while the account HOME remains read-only.
# Chromium's crash database and application caches must use those writable roots.
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-/tmp/wanglab-runtime/config}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-/tmp/wanglab-runtime/cache}"
mkdir -p -m 0700 "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME"

if [[ -n "${WANGLAB_TERMINAL_GPU_UUID:-}" ]]; then
    test "${CUDA_DEVICE_MEMORY_LIMIT:-}" = 8g
    test "${CUDA_DEVICE_MEMORY_SHARED_CACHE:-}" = /tmp/wanglab-gpu/memory.cache
    mkdir -p -m 0700 /tmp/wanglab-gpu
    python3 -c 'from ctypes import CDLL; CDLL("/opt/wangh/libvgpu.so")'
    test "$(nvidia-smi --query-gpu=uuid --format=csv,noheader)" = "$WANGLAB_TERMINAL_GPU_UUID"
fi

mkdir -p "$AGENT_WORKSPACE"
pids=()

shutdown() {
    trap - TERM INT EXIT
    if [[ -n "${browser_proxy_pid:-}" ]]; then
        kill -TERM "$browser_proxy_pid" 2>/dev/null || true
    fi
    if ((${#pids[@]})); then
        kill -TERM "${pids[@]}" 2>/dev/null || true
        wait "${pids[@]}" 2>/dev/null || true
    fi
}
trap shutdown TERM INT EXIT

# Chromium's managed policy sends every browser request through this loopback
# proxy, which refuses Docker, host, link-local and other non-public targets.
# It is supervised separately: a proxy crash fails browser requests closed but
# must not tear down the user's shells and running processes.
browser_proxy_pid=""
if [[ "${WANGLAB_BROWSER_EGRESS_PROXY:-true}" == "true" && -f /opt/wangh/browser_egress_proxy.py ]]; then
    (
        child=""
        trap '[[ -n "$child" ]] && kill -TERM "$child" 2>/dev/null; exit 0' TERM INT
        while true; do
            python3 /opt/wangh/browser_egress_proxy.py &
            child="$!"
            wait "$child" || true
            sleep 1
        done
    ) &
    browser_proxy_pid="$!"
fi

/app/open-terminal-entrypoint.sh run \
    --host 127.0.0.1 \
    --port 8001 \
    --cwd "$AGENT_WORKSPACE" &
pids+=("$!")

(
    cd /opt/wangh
    export AGENT_GATEWAY_MODE=executor
    exec uvicorn gateway:app \
        --loop asyncio \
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
