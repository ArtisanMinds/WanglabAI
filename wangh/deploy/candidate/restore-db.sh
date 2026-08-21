#!/usr/bin/env bash
set -Eeuo pipefail

# Restore a PostgreSQL custom-format dump into the candidate database only.
# This script intentionally never discovers a production container by name.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
COMPOSE_FILE="$SCRIPT_DIR/compose.yaml"
ENV_FILE="${CANDIDATE_ENV_FILE:-$SCRIPT_DIR/.env}"
DUMP_FILE="${CANDIDATE_DB_DUMP:-/home/wanglab/member/openwebui-backups/openwebui-20260816_221142.dump}"
PROJECT="wanglabai-candidate"
CONTAINER="wanglabai-candidate-postgres"
CONFIRM=false
DRY_RUN=false

die() {
  printf 'candidate restore: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: restore-db.sh [--confirm-candidate-reset] [--dry-run] [--dump FILE] [--env-file FILE]

The default dump is /home/wanglab/member/openwebui-backups/openwebui-20260816_221142.dump.
The confirmation flag is mandatory because the candidate database is recreated.
EOF
}

while (($#)); do
  case "$1" in
    --confirm-candidate-reset|--yes)
      CONFIRM=true
      ;;
    --dry-run)
      DRY_RUN=true
      ;;
    --dump)
      (($# >= 2)) || die "--dump requires a path"
      DUMP_FILE="$2"
      shift
      ;;
    --env-file)
      (($# >= 2)) || die "--env-file requires a path"
      ENV_FILE="$2"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "unknown argument: $1 (use --help)"
      ;;
  esac
  shift
done

[[ -f "$COMPOSE_FILE" ]] || die "missing candidate compose file: $COMPOSE_FILE"
if [[ "$DRY_RUN" == true && ! -f "$ENV_FILE" && -f "$SCRIPT_DIR/.env.example" ]]; then
  ENV_FILE="$SCRIPT_DIR/.env.example"
fi
[[ -f "$ENV_FILE" ]] || die "missing env file: $ENV_FILE (copy .env.example first)"
[[ -f "$DUMP_FILE" ]] || die "dump does not exist: $DUMP_FILE"

command -v docker >/dev/null 2>&1 || die "docker is required"

# Never allow a caller to redirect this helper to the production project.
if [[ "$PROJECT" != "wanglabai-candidate" || "$CONTAINER" != "wanglabai-candidate-postgres" ]]; then
  die "internal candidate safety invariant failed"
fi
if [[ "$PROJECT" == *open-webui* || "$CONTAINER" == *open-webui* || "$PROJECT" == *3001* || "$CONTAINER" == *3001* ]]; then
  die "refusing a production-looking project/container"
fi
if [[ "$DUMP_FILE" == *"open-webui"* && "$DUMP_FILE" != /home/wanglab/member/openwebui-backups/* ]]; then
  die "refusing a dump path outside the approved backup directory"
fi
agent_data_dir="${CANDIDATE_AGENT_DATA_DIR:-/home/SATA/WanglabAI/wanglab-harness-candidate}"
case "$agent_data_dir" in
  *open-webui*|*openwebui*|/var/lib/docker/volumes/*)
    die "refusing a production-looking or Docker-volume workspace path: $agent_data_dir"
    ;;
esac

compose=(docker compose --project-name "$PROJECT" --file "$COMPOSE_FILE" --env-file "$ENV_FILE")

validate_config() {
  local config_json
  config_json="$("${compose[@]}" config --format json)" || die "candidate compose config is invalid"
  python3 - "$config_json" <<'PY'
import json
import sys

data = json.loads(sys.argv[1])
assert data.get("name") == "wanglabai-candidate", "unexpected compose project"
services = data.get("services") or {}
assert set(services) == {
    "postgres", "redis", "dsh-worker-1", "dsh-worker-2",
    "dsh-worker-3", "dsh-worker-4", "webui"
}, "unexpected service set"
for name, service in services.items():
    text = json.dumps(service, sort_keys=True).lower()
    assert "open-webui" not in text and "openwebui" not in text, f"production name in {name} service"
    assert "/var/lib/docker/volumes/" not in text, f"host Docker volume in {name} service"
    assert "3001" not in text, f"production port in {name} service"
for volume_name in (data.get("volumes") or {}):
    assert volume_name.startswith("wanglabai-candidate-"), f"unsafe volume {volume_name}"
ports = services["webui"].get("ports") or []
assert len(ports) == 1, "candidate must expose exactly one host port"
port_text = json.dumps(ports[0], sort_keys=True)
assert "9876" in port_text and "3001" not in port_text, "candidate host port is not 9876"
print("candidate compose safety checks: ok")
PY
}

validate_config

existing_network="$(docker network ls -q --filter 'name=^wanglabai-candidate$' | head -n 1)"
if [[ -n "$existing_network" ]]; then
  network_labels="$(docker inspect -f '{{index .Labels "com.docker.compose.project"}}/{{index .Labels "com.docker.compose.network"}}' "$existing_network" 2>/dev/null || true)"
  [[ "$network_labels" == "$PROJECT/wanglabai-candidate" ]] \
    || die "candidate network name is already owned by an unexpected network: $network_labels"
fi

if [[ "$DRY_RUN" == true ]]; then
  printf 'candidate restore dry-run: no containers or data changed\n'
  printf 'dump: %s\n' "$DUMP_FILE"
  exit 0
fi

[[ "$CONFIRM" == true ]] || die "database recreation requires --confirm-candidate-reset"

# The candidate application must not hold connections while the database is
# recreated. This check never stops a container, and it cannot match production.
if [[ -n "$(docker ps -aq --filter "name=^/${CONTAINER}$")" ]]; then
  labels="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}/{{index .Config.Labels "com.docker.compose.service"}}' "$CONTAINER" 2>/dev/null || true)"
  [[ "$labels" == "$PROJECT/postgres" ]] || die "postgres name is owned by an unexpected project: $labels"
fi
if [[ -n "$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=webui")" ]]; then
  die "candidate webui is running; stop only $PROJECT/webui, then retry"
fi

"${compose[@]}" up -d postgres >/dev/null
for _ in {1..60}; do
  state="$(docker inspect -f '{{.State.Health.Status}}' "$CONTAINER" 2>/dev/null || true)"
  [[ "$state" == healthy ]] && break
  sleep 1
done
[[ "$(docker inspect -f '{{.State.Health.Status}}' "$CONTAINER" 2>/dev/null || true)" == healthy ]] \
  || die "candidate postgres did not become healthy"

project_label="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$CONTAINER")"
service_label="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$CONTAINER")"
[[ "$project_label" == "$PROJECT" && "$service_label" == postgres ]] \
  || die "refusing postgres container with unexpected Compose ownership"
container_name="$(docker inspect -f '{{.Name}}' "$CONTAINER" | sed 's#^/##')"
[[ "$container_name" == "$CONTAINER" ]] || die "unexpected postgres container name"
mount_names="$(docker inspect -f '{{range .Mounts}}{{if .Name}}{{.Name}}{{"\n"}}{{end}}{{end}}' "$CONTAINER")"
while IFS= read -r mount_name; do
  [[ -z "$mount_name" ]] && continue
  [[ "$mount_name" == "wanglabai-candidate-postgres" ]] \
    || die "postgres uses an unexpected volume: $mount_name"
done <<< "$mount_names"

# Validate the dump before dropping the candidate database.
docker exec -i "$CONTAINER" sh -ceu \
  'pg_restore --list >/dev/null' < "$DUMP_FILE" \
  || die "dump is not a readable PostgreSQL custom/tar format dump"

# Preserve an existing candidate database before recreating it. This path is
# separate from every production backup and is never used as a restore target.
db_exists="$(docker exec "$CONTAINER" sh -ceu '
  case "$POSTGRES_DB" in
    ""|*[!a-zA-Z0-9_]* ) exit 42 ;;
  esac
  printf "SELECT 1 FROM pg_database WHERE datname = '\''%s'\'';\\n" "$POSTGRES_DB" \
    | psql --username "$POSTGRES_USER" --dbname postgres --tuples-only --no-align \
    | tr -d "[:space:]"
')"
if [[ "$db_exists" == 1 ]]; then
  backup_dir="${CANDIDATE_BACKUP_DIR:-/home/wanglab/member/openwebui-backups/candidate-pre-restore}"
  case "$backup_dir" in
    *open-webui*|*openwebui*/production*|/var/lib/docker/volumes/*)
      die "refusing a production-looking candidate backup path: $backup_dir"
      ;;
  esac
  mkdir -p "$backup_dir"
  chmod 0700 "$backup_dir"
  backup_file="$backup_dir/candidate-pre-restore-$(date -u +%Y%m%dT%H%M%SZ).dump"
  docker exec "$CONTAINER" sh -ceu '
    pg_dump --format=custom --no-owner --no-privileges \
      --username "$POSTGRES_USER" --dbname "$POSTGRES_DB"
  ' > "$backup_file"
  chmod 0600 "$backup_file"
  printf 'candidate pre-restore backup: %s\n' "$backup_file"
fi

docker exec "$CONTAINER" sh -ceu '
  : "${POSTGRES_DB:?POSTGRES_DB is missing}"
  : "${POSTGRES_USER:?POSTGRES_USER is missing}"
  case "$POSTGRES_DB" in
    postgres|template0|template1|openwebui|open-webui) exit 42 ;;
  esac
  dropdb --if-exists --username "$POSTGRES_USER" --maintenance-db postgres "$POSTGRES_DB"
  createdb --username "$POSTGRES_USER" "$POSTGRES_DB"
'

# Some historical backups contain rows whose parent chat/file was purged
# without the corresponding link row.  A strict restore stops after loading
# the data section when PostgreSQL adds that FK, leaving a deceptively partial
# candidate database.  Let pg_restore finish every item, then reject only
# unexpected errors; FK validation errors are retained in the candidate log so
# the test environment remains usable and the source dump is untouched.
restore_log="$(mktemp "${TMPDIR:-/tmp}/wanglabai-candidate-restore.XXXXXX.log")"
set +e
docker exec -i "$CONTAINER" sh -ceu '
  pg_restore --no-owner --no-privileges \
    --username "$POSTGRES_USER" --dbname "$POSTGRES_DB"
' < "$DUMP_FILE" 2>"$restore_log"
restore_status=$?
set -e
if ((restore_status != 0)); then
  # pg_restore prints the generic "could not execute query" wrapper on the
  # line before the actual PostgreSQL diagnostic, so classify fatal transport
  # and input errors explicitly instead of matching individual lines.
  if grep -Eiq 'fatal:|connection to .* failed|out of memory|input file is too short|could not open input file|invalid archive|permission denied' "$restore_log"; then
    sed -n '1,120p' "$restore_log" >&2
    rm -f "$restore_log"
    die "candidate database restore failed (status $restore_status)"
  fi
  printf 'candidate restore warning: historical orphan rows prevented one or more foreign keys; data restore completed\n' >&2
fi
if [[ -s "$restore_log" ]]; then
  printf 'candidate restore diagnostics: %s\n' "$restore_log" >&2
fi

# A production dump may contain a production Terminal URL in the persistent
# OpenWebUI config row. Rewrite only that row to the candidate service so a
# restored candidate cannot call back into production.
terminal_key="${CANDIDATE_TERMINALS_API_KEY:-}"
if [[ -z "$terminal_key" && -f "$ENV_FILE" ]]; then
  terminal_key="$(sed -n 's/^CANDIDATE_TERMINALS_API_KEY=//p' "$ENV_FILE" | tail -n 1)"
fi
[[ -n "$terminal_key" ]] || die "candidate terminal key is required to rewrite restored config"
[[ "$terminal_key" != replace-with-* ]] || die "replace the candidate terminal key before restoring"
terminal_json="$(python3 - "$terminal_key" <<'PY'
import json
import sys

key = sys.argv[1]
print(json.dumps([{
    "id": "wanglabai-candidate-terminal",
    "name": "Wanglab Candidate Terminal",
    "url": "http://127.0.0.1:3000",
    "path": "/openapi.json",
    "key": key,
    "auth_type": "bearer",
    "enabled": True,
    "config": {
        "agent_policy_enabled": True,
        "agent_policy_id": "wanglabai-candidate",
    },
}], separators=(",", ":")))
PY
)"
terminal_json_b64="$(printf '%s' "$terminal_json" | base64 | tr -d '\n')"
docker exec -e "TERMINAL_JSON_B64=$terminal_json_b64" "$CONTAINER" sh -ceu '
  printf "WITH payload AS (SELECT convert_from(decode('\''%s'\'', '\''base64'\''), '\''UTF8'\'')::jsonb AS value)\nUPDATE config\nSET data = jsonb_set(data::jsonb, string_to_array(\$\$terminal_server.connections\$\$,\$\$\.\$\$), (SELECT value FROM payload), true)::json,\n    version = COALESCE(version, 0) + 1,\n    updated_at = NOW()\nWHERE id = (SELECT id FROM config ORDER BY id DESC LIMIT 1);\n" "$TERMINAL_JSON_B64" \
    | psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB"
'

printf 'candidate database restored from %s\n' "$DUMP_FILE"
printf 'candidate services remain stopped; start with: %q\n' "${compose[*]} up -d"
# The dump can also carry provider addresses from the production network.
# Preserve restored model aliases/urlIdx values, but make every slot use the
# isolated candidate New API relay before WebUI can start.
new_api_key="${CANDIDATE_NEW_API_KEY:-}"
if [[ -z "$new_api_key" && -f "$ENV_FILE" ]]; then
  new_api_key="$(sed -n 's/^CANDIDATE_NEW_API_KEY=//p' "$ENV_FILE" | tail -n 1)"
fi
new_api_base_url="${CANDIDATE_NEW_API_BASE_URL:-http://host.docker.internal:4433/v1}"
[[ -n "$new_api_key" ]] || die "candidate New API key is required to rewrite restored provider config"
[[ "$new_api_key" != replace-with-* ]] || die "replace the candidate New API key before restoring"
[[ "$new_api_base_url" != replace-with-* ]] || die "replace the candidate New API base URL before restoring"

provider_slots="$(docker exec "$CONTAINER" psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -Atc "SELECT GREATEST(COALESCE(jsonb_array_length(data::jsonb #> '{openai,api_base_urls}'), 0), 1) FROM config ORDER BY id DESC LIMIT 1")"
[[ "$provider_slots" =~ ^[0-9]+$ ]] || die "could not determine restored provider slot count"
provider_json="$(python3 - "$new_api_base_url" "$new_api_key" "$provider_slots" <<'PY'
import json
import sys

base_url, api_key, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
print(json.dumps({"urls": [base_url] * count, "keys": [api_key] * count}, separators=(",", ":")))
PY
)"
provider_json_b64="$(printf '%s' "$provider_json" | base64 | tr -d '\n')"
docker exec -e "PROVIDER_JSON_B64=$provider_json_b64" "$CONTAINER" sh -ceu '
  printf "WITH payload AS (SELECT convert_from(decode('\''%s'\'', '\''base64'\''), '\''UTF8'\'')::jsonb AS value)\nUPDATE config\nSET data = jsonb_set(\n      jsonb_set(data::jsonb, ARRAY['\''openai'\'','\''api_base_urls'\''], (SELECT value->'\''urls'\'' FROM payload), true),\n      ARRAY['\''openai'\'','\''api_keys'\''], (SELECT value->'\''keys'\'' FROM payload), true\n    )::json,\n    version = COALESCE(version, 0) + 1,\n    updated_at = NOW()\nWHERE id = (SELECT id FROM config ORDER BY id DESC LIMIT 1);\n" "$PROVIDER_JSON_B64" \\
    | psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB"
'
