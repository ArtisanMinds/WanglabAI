#!/usr/bin/env bash

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )
cd "$SCRIPT_DIR" || exit

if [ -n "${WEBUI_SECRET_KEY_FILE}" ]; then
    KEY_FILE="${WEBUI_SECRET_KEY_FILE}"
else
    KEY_FILE="${DATA_DIR:-${SCRIPT_DIR}/data}/.webui_secret_key"
fi

PORT="${PORT:-8080}"
HOST="${HOST:-0.0.0.0}"
if test "$WEBUI_SECRET_KEY $WEBUI_JWT_SECRET_KEY" = " "; then
  echo "Loading WEBUI_SECRET_KEY from file, not provided as an environment variable."

  if ! [ -e "$KEY_FILE" ]; then
    echo "Generating WEBUI_SECRET_KEY"
    mkdir -p "$(dirname "$KEY_FILE")"
    umask 077
    TEMP_KEY_FILE="${KEY_FILE}.tmp.$$"
    head -c 32 /dev/urandom | base64 > "$TEMP_KEY_FILE"
    mv "$TEMP_KEY_FILE" "$KEY_FILE"
  fi

  echo "Loading WEBUI_SECRET_KEY from $KEY_FILE"
  WEBUI_SECRET_KEY=$(cat "$KEY_FILE")
fi

# Agent payload encryption must survive container replacement. By default it
# follows the persistent WebUI key above, while still allowing key separation.
AGENT_RUNTIME_SECRET="${AGENT_RUNTIME_SECRET:-$WEBUI_SECRET_KEY}"
export AGENT_RUNTIME_SECRET

if [[ "${USE_CUDA_DOCKER,,}" == "true" ]]; then
  echo "CUDA is enabled, appending LD_LIBRARY_PATH to include torch/cudnn & cublas libraries."
  export LD_LIBRARY_PATH="$LD_LIBRARY_PATH:/usr/local/lib/python3.11/site-packages/torch/lib:/usr/local/lib/python3.11/site-packages/nvidia/cudnn/lib"
fi

# Check if SPACE_ID is set, if so, configure for space
if [ -n "$SPACE_ID" ]; then
  echo "Configuring for HuggingFace Space deployment"
  if [ -n "$ADMIN_USER_EMAIL" ] && [ -n "$ADMIN_USER_PASSWORD" ]; then
    echo "Admin user configured, creating"
    WEBUI_SECRET_KEY="$WEBUI_SECRET_KEY" uvicorn open_webui.main:app --host "$HOST" --port "$PORT" --forwarded-allow-ips '*' &
    webui_pid=$!
    echo "Waiting for webui to start..."
    while ! curl -s "http://localhost:${PORT}/health" > /dev/null; do
      sleep 1
    done
    echo "Creating admin user..."
    curl \
      -X POST "http://localhost:${PORT}/api/v1/auths/signup" \
      -H "accept: application/json" \
      -H "Content-Type: application/json" \
      -d "{ \"email\": \"${ADMIN_USER_EMAIL}\", \"password\": \"${ADMIN_USER_PASSWORD}\", \"name\": \"Admin\" }"
    echo "Shutting down webui..."
    kill $webui_pid
  fi

  export WEBUI_URL=${SPACE_HOST}
fi

PYTHON_CMD=$(command -v python3 || command -v python)
UVICORN_WORKERS="${UVICORN_WORKERS:-1}"

# If script is called with arguments, use them; otherwise use default workers
if [ "$#" -gt 0 ]; then
    ARGS=("$@")
else
    ARGS=(--workers "$UVICORN_WORKERS")
fi

# Do migrate before starting
echo "Running database migrations..."
if ! "$PYTHON_CMD" -m open_webui.migrate; then
    echo "Database migrations failed; refusing to start Open WebUI." >&2
    exit 1
fi

# Run Uvicorn and the durable Agent queue worker under one signal supervisor.
echo "Starting Open WebUI on http://$HOST:$PORT with $UVICORN_WORKERS workers..."
export WEBUI_SECRET_KEY
ENABLE_DB_MIGRATIONS=False "$PYTHON_CMD" -m uvicorn open_webui.main:app \
    --host "$HOST" \
    --port "$PORT" \
    --forwarded-allow-ips '*' \
    "${ARGS[@]}" &
webui_pid=$!

agent_pid=""
agent_redis_url="${AGENT_REDIS_URL:-${REDIS_URL:-${WEBSOCKET_REDIS_URL:-}}}"
if [[ ("${ENABLE_AGENT_RUNTIME:-true}" == "true" || "${ENABLE_AGENT_RUNTIME:-true}" == "True") && -n "$agent_redis_url" ]]; then
    export AGENT_RUNTIME_INTERNAL_URL="${AGENT_RUNTIME_INTERNAL_URL:-http://127.0.0.1:${PORT}/internal/v1}"
    echo "Starting Wanglab Agent runtime..."
    node /app/agent-runtime/src/index.js &
    agent_pid=$!
elif [[ "${ENABLE_AGENT_RUNTIME:-true}" == "true" || "${ENABLE_AGENT_RUNTIME:-true}" == "True" ]]; then
    echo "Wanglab Agent runtime is disabled because no Redis URL is configured."
fi

shutdown() {
    trap - TERM INT
    if [ -n "$agent_pid" ] && kill -0 "$agent_pid" 2>/dev/null; then
        kill -TERM "$agent_pid" 2>/dev/null || true
    fi
    if kill -0 "$webui_pid" 2>/dev/null; then
        kill -TERM "$webui_pid" 2>/dev/null || true
    fi
    wait "$agent_pid" 2>/dev/null || true
    wait "$webui_pid" 2>/dev/null || true
}

trap shutdown TERM INT

if [ -n "$agent_pid" ]; then
    wait -n "$webui_pid" "$agent_pid"
    exit_code=$?
else
    wait "$webui_pid"
    exit_code=$?
fi

shutdown
exit "$exit_code"
