#!/usr/bin/env bash
set -Eeuo pipefail

export HOME="${HOME:-/home/user}"
export DSH_HOME="${DSH_HOME:-$HOME/.wangh}"
export AGENT_WORKSPACE="${AGENT_WORKSPACE:-$HOME/workspace}"
export DSH_PERMISSION_MODE="${DSH_PERMISSION_MODE:-workspace-write}"

if [[ -z "${AGENT_HARNESS_DSH_KEY:-}" ]]; then
    echo "AGENT_HARNESS_DSH_KEY is required" >&2
    exit 78
fi

mkdir -p "$DSH_HOME" "$AGENT_WORKSPACE"
pids=()

shutdown() {
    trap - TERM INT EXIT
    if ((${#pids[@]})); then
        kill -TERM "${pids[@]}" 2>/dev/null || true
        wait "${pids[@]}" 2>/dev/null || true
    fi
}
trap shutdown TERM INT EXIT

(
    cd "$AGENT_WORKSPACE"
    # Managed catalog routes must resolve a local marker to remain selectable.
    # Relay inference still requires the admission service's run-scoped token.
    export WANGLAB_DSH_CATALOG_ONLY=wangh-catalog-only
    export WANGLAB_DSH_DATE_CONTEXT=1
    # Cordis watches profile settings through Node's module-loader internals.
    exec node --expose-internals /opt/dsh-runtime/node_modules/@deepseek-ai/dsh/lib/bin.js \
        --profile web --patch /opt/wangh/wanglab.patch.yml \
        --host 127.0.0.1 \
        --port 8765 \
        --no-open
) &
pids+=("$!")

(
    cd /opt/wangh
    export AGENT_GATEWAY_MODE=dsh-worker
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
