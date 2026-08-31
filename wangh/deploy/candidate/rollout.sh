#!/usr/bin/env bash
set -Eeuo pipefail

# Roll one already-provisioned set of candidate runtime images without changing
# production or deleting candidate user data. The Terminal policy is part of
# the image rollout so existing users cannot keep booting an older executor.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
COMPOSE_FILE="$SCRIPT_DIR/compose.yaml"
ENV_FILE="${CANDIDATE_ENV_FILE:-$SCRIPT_DIR/.env}"
PROJECT="wanglabai-candidate"
WEBUI_CONTAINER="wanglabai-candidate-webui"
DSH_SERVICES=(dsh-worker-1 dsh-worker-2 dsh-worker-3 dsh-worker-4)
DSH_CONTAINERS=(
  wanglabai-candidate-dsh-worker-1
  wanglabai-candidate-dsh-worker-2
  wanglabai-candidate-dsh-worker-3
  wanglabai-candidate-dsh-worker-4
)
REFRESH_ALL=false
DRY_RUN=false

die() {
  printf 'candidate rollout: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: rollout.sh [--env-file FILE] [--refresh-all] [--dry-run]

Updates only the candidate's four shared DSH workers and WebUI, synchronizes the
candidate executor policy image, and refreshes matching idle executors without
resetting user HOME or workspace data. --refresh-all also stops active candidate
executors; use it only during an announced candidate maintenance window.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file)
      [[ $# -ge 2 ]] || die "--env-file requires a path"
      ENV_FILE="$2"
      shift 2
      ;;
    --refresh-all)
      REFRESH_ALL=true
      shift
      ;;
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "unknown argument: $1"
      ;;
  esac
done

[[ "$PROJECT" == "wanglabai-candidate" ]] || die "candidate project invariant failed"
[[ "$WEBUI_CONTAINER" == "wanglabai-candidate-webui" ]] \
  || die "candidate container invariant failed"
[[ -f "$COMPOSE_FILE" ]] || die "missing candidate Compose file"
[[ -f "$ENV_FILE" ]] || die "missing candidate environment file: $ENV_FILE"
command -v docker >/dev/null 2>&1 || die "docker is required"
command -v python3 >/dev/null 2>&1 || die "python3 is required"

compose=(
  docker compose
  --project-name "$PROJECT"
  --file "$COMPOSE_FILE"
  --env-file "$ENV_FILE"
)

# Validate the fully resolved Compose document before invoking Docker. Secrets
# are consumed through stdin and are never printed or placed in command args.
"${compose[@]}" config --format json | python3 -c '
import json
import sys

data = json.load(sys.stdin)


def check(condition, message):
    if not condition:
        raise SystemExit(message)


check(data.get("name") == "wanglabai-candidate", "unexpected Compose project")
services = data.get("services") or {}
check(
    set(services)
    == {
        "postgres", "redis", "dsh-worker-1", "dsh-worker-2",
        "dsh-worker-3", "dsh-worker-4", "webui",
    },
    "unexpected service set",
)
webui = services["webui"]
check(
    webui.get("container_name") == "wanglabai-candidate-webui",
    "unexpected WebUI container",
)
ports = webui.get("ports") or []
check(len(ports) == 1, "candidate must publish exactly one port")
port = ports[0]
check(str(port.get("published")) == "9876", "candidate host port must be 9876")
check(str(port.get("target")) == "8080", "candidate container port must be 8080")
check(port.get("host_ip") == "127.0.0.1", "candidate port must bind loopback")
for name in ("dsh-worker-1", "dsh-worker-2", "dsh-worker-3", "dsh-worker-4"):
    worker = services[name]
    suffix = name.rsplit("-", 1)[-1]
    check(
        worker.get("container_name") == f"wanglabai-candidate-dsh-worker-{suffix}",
        f"unexpected {name} container",
    )
    check(not worker.get("ports"), f"{name} must not publish a host port")
    worker_environment = worker.get("environment") or {}
    check(bool(worker_environment.get("AGENT_HARNESS_DSH_KEY")), f"{name} key is missing")
    check(
        worker_environment.get("AGENT_RUNTIME_SECRET")
        == (webui.get("environment") or {}).get("AGENT_RUNTIME_SECRET"),
        f"{name} runtime secret mismatch",
    )
volumes = data.get("volumes") or {}
check(volumes, "candidate volumes are missing")
for name, value in volumes.items():
    external_name = (value or {}).get("name", name)
    check(external_name.startswith("wanglabai-candidate-"), f"unsafe volume {external_name}")
environment = webui.get("environment") or {}
check(
    environment.get("AGENT_HARNESS_DSH_URLS")
    == (
        "http://dsh-worker-1:8000,http://dsh-worker-2:8000,"
        "http://dsh-worker-3:8000,http://dsh-worker-4:8000"
    ),
    "candidate shared DSH pool mismatch",
)
check(bool(environment.get("AGENT_HARNESS_DSH_KEY")), "candidate shared DSH key is missing")
check(
    "AGENT_RUNTIME_PREWARM_ON_AUTH" not in environment,
    "candidate must not reintroduce authentication-time executor warmup",
)
check(
    int(environment.get("AGENT_RUNTIME_LOCAL_CONCURRENCY") or 0) >= 64,
    "candidate local Agent concurrency must be at least 64",
)
check(
    environment.get("TERMINALS_INSTANCE_NAMESPACE") == "wanglabai-candidate",
    "candidate Terminal namespace invariant failed",
)
check(
    environment.get("AGENT_TERMINAL_POLICY_ID") == "wanglabai-candidate",
    "candidate Terminal policy invariant failed",
)
' || die "candidate Compose safety validation failed"

resolved_config="$("${compose[@]}" config --format json)"
readarray -t image_refs < <(
  python3 -c '
import json
import sys
data = json.load(sys.stdin)
webui = data["services"]["webui"]
environment = webui.get("environment") or {}
print(webui.get("image") or "")
print(environment.get("AGENT_TERMINAL_IMAGE") or "")
print(data["services"]["dsh-worker-1"].get("image") or "")
print(data["services"]["dsh-worker-2"].get("image") or "")
print(data["services"]["dsh-worker-3"].get("image") or "")
print(data["services"]["dsh-worker-4"].get("image") or "")
' <<<"$resolved_config"
)
unset resolved_config

webui_image="${image_refs[0]:-}"
executor_image="${image_refs[1]:-}"
dsh_worker_1_image="${image_refs[2]:-}"
dsh_worker_2_image="${image_refs[3]:-}"
dsh_worker_3_image="${image_refs[4]:-}"
dsh_worker_4_image="${image_refs[5]:-}"
[[ -n "$webui_image" && -n "$executor_image" && -n "$dsh_worker_1_image" && -n "$dsh_worker_2_image" && -n "$dsh_worker_3_image" && -n "$dsh_worker_4_image" ]] \
  || die "candidate runtime images are not configured"
for image in "$dsh_worker_2_image" "$dsh_worker_3_image" "$dsh_worker_4_image"; do
  [[ "$dsh_worker_1_image" == "$image" ]] \
    || die "candidate DSH workers must use one immutable DSH image"
done
for image in "$webui_image" "$dsh_worker_1_image" "$executor_image"; do
  [[ "$image" != "wanglabai:0.5.10" ]] || die "refusing the production image"
  docker image inspect "$image" >/dev/null 2>&1 \
    || die "candidate image is not present locally: $image"
done
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.title"}}' "$webui_image")" == "WanglabAI" ]] \
  || die "candidate WebUI image has the wrong runtime role"
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.title"}}' "$dsh_worker_1_image")" == "WanglabAI DSH Worker" ]] \
  || die "candidate DSH image has the wrong runtime role"
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.title"}}' "$executor_image")" == "WanglabAI Executor" ]] \
  || die "candidate executor image has the wrong runtime role"

production_present=false
production_image=""
production_id=""
production_ports=""
if docker container inspect open-webui >/dev/null 2>&1; then
  production_present=true
  production_image="$(docker inspect -f '{{.Config.Image}}' open-webui)"
  production_id="$(docker inspect -f '{{.Image}}' open-webui)"
  production_ports="$(docker inspect -f '{{json .NetworkSettings.Ports}}' open-webui)"
  [[ "$production_image" == "wanglabai:0.5.10" ]] \
    || die "production image invariant failed"
  [[ "$production_ports" == *'"HostPort":"3001"'* ]] \
    || die "production port invariant failed"
fi

printf 'candidate rollout: webui=%s dsh=%s executor=%s refresh=%s\n' \
  "$webui_image" "$dsh_worker_1_image" "$executor_image" \
  "$([[ "$REFRESH_ALL" == true ]] && printf all || printf idle)"
if [[ "$DRY_RUN" == true ]]; then
  printf 'candidate rollout dry-run: validation passed; no containers or policies changed\n'
  exit 0
fi

wait_healthy() {
  local container="$1"
  local label="$2"
  local health=""
  for _attempt in $(seq 1 60); do
    health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$container" 2>/dev/null || true)"
    [[ "$health" == "healthy" ]] && return 0
    [[ "$health" != "unhealthy" ]] || die "$label became unhealthy"
    sleep 2
  done
  die "$label did not become healthy"
}

# Bring up the shared hot pool before switching WebUI traffic to it. Updating
# one worker at a time keeps the remaining state shards available.
for index in "${!DSH_SERVICES[@]}"; do
  service="${DSH_SERVICES[$index]}"
  container="${DSH_CONTAINERS[$index]}"
  "${compose[@]}" up -d --no-deps "$service"
  wait_healthy "$container" "candidate $service"
  [[ "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}/{{index .Config.Labels "com.docker.compose.service"}}' "$container")" == "$PROJECT/$service" ]] \
    || die "candidate $service ownership check failed"
  [[ "$(docker inspect -f '{{.Image}}' "$container")" == "$(docker image inspect -f '{{.Id}}' "$dsh_worker_1_image")" ]] \
    || die "candidate $service is not running the requested image"
done

"${compose[@]}" up -d --no-deps webui
wait_healthy "$WEBUI_CONTAINER" "candidate WebUI"
[[ "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}/{{index .Config.Labels "com.docker.compose.service"}}' "$WEBUI_CONTAINER")" == "$PROJECT/webui" ]] \
  || die "candidate container ownership check failed"
[[ "$(docker inspect -f '{{.Image}}' "$WEBUI_CONTAINER")" == "$(docker image inspect -f '{{.Id}}' "$webui_image")" ]] \
  || die "candidate WebUI is not running the requested image"

refresh_idle=true
[[ "$REFRESH_ALL" == true ]] && refresh_idle=false
docker exec -i \
  -e "WANGH_ROLLOUT_AGENT_IMAGE=$executor_image" \
  -e "WANGH_ROLLOUT_ONLY_IDLE=$refresh_idle" \
  "$WEBUI_CONTAINER" python - <<'PY'
import json
import os
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from open_webui.utils.agent_terminal import expected_agent_policy, policy_matches

base_url = "http://127.0.0.1:3000"
policy_id = "wanglabai-candidate"
api_key = os.environ["TERMINALS_API_KEY"]
executor_image = os.environ["WANGH_ROLLOUT_AGENT_IMAGE"]
only_idle = os.environ["WANGH_ROLLOUT_ONLY_IDLE"].lower() == "true"
headers = {
    "Authorization": f"Bearer {api_key}",
    "Content-Type": "application/json",
}


def call(method: str, path: str, body=None, *, allow_missing: bool = False):
    payload = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(base_url + path, data=payload, headers=headers, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            raw = response.read()
            return response.status, json.loads(raw or b"null")
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:500]
        if allow_missing and error.code == 404:
            return error.code, None
        raise RuntimeError(f"{method} {path}: HTTP {error.code}: {detail}") from error


expected = expected_agent_policy()
if expected.get("image") != executor_image:
    raise RuntimeError("candidate executor image does not match the WebUI runtime environment")

path = f"/api/v1/policies/{quote(policy_id, safe='')}"
status, response = call("GET", path, allow_missing=True)
current = response.get("data") if status == 200 and isinstance(response, dict) else {}
current = current if isinstance(current, dict) else {}
current_env = current.get("env") if isinstance(current.get("env"), dict) else {}
expected_env = expected.get("env") if isinstance(expected.get("env"), dict) else {}
policy = {**current, **expected, "env": {**current_env, **expected_env}}
_status, configured = call("PUT", path, policy)
configured_data = configured.get("data") if isinstance(configured, dict) else None
if not policy_matches(configured_data, expected):
    raise RuntimeError("candidate Terminal policy does not match the requested Agent image and limits")

_status, refresh = call(
    "POST",
    "/api/v1/terminals/refresh",
    {
        "policy_id": policy_id,
        "only_idle": only_idle,
        "reset": False,
    },
)
if not isinstance(refresh, dict) or refresh.get("reset") != 0:
    raise RuntimeError("candidate Terminal refresh returned an unsafe reset result")
print(
    "candidate Terminal policy synchronized; "
    f"matched={refresh.get('matched', 0)} "
    f"refreshed={refresh.get('refreshed', 0)} "
    f"skipped_active={refresh.get('skipped_active', 0)}"
)
PY

if [[ "$production_present" == true ]]; then
  [[ "$(docker inspect -f '{{.Config.Image}}' open-webui)" == "$production_image" ]] \
    || die "production image changed during candidate rollout"
  [[ "$(docker inspect -f '{{.Image}}' open-webui)" == "$production_id" ]] \
    || die "production image ID changed during candidate rollout"
  [[ "$(docker inspect -f '{{json .NetworkSettings.Ports}}' open-webui)" == "$production_ports" ]] \
    || die "production ports changed during candidate rollout"
fi

printf 'candidate rollout complete: http://127.0.0.1:9876\n'
