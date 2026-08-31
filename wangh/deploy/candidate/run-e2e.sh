#!/usr/bin/env bash
set -Eeuo pipefail

# Run the browser suite against the disposable candidate only. The script
# creates (or resets) one ordinary candidate user inside the candidate WebUI
# database so no production credential is ever needed for browser evidence.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/../../.." && pwd -P)"
ENV_FILE="${CANDIDATE_ENV_FILE:-$SCRIPT_DIR/.env}"
TARGET="${WANGH_E2E_TARGET:-candidate}"
case "$TARGET" in
  candidate)
    PROJECT="wanglabai-candidate"
    WEBUI_CONTAINER="wanglabai-candidate-webui"
    EXPECTED_PORT="9876"
    ;;
  rc13)
    PROJECT="wanglabai-rc13"
    WEBUI_CONTAINER="wanglabai-rc13-webui"
    EXPECTED_PORT="9900"
    ;;
  *)
    printf 'candidate e2e: unsupported target: %s\n' "$TARGET" >&2
    exit 1
    ;;
esac
BASE_URL="${CYPRESS_BASE_URL:-http://127.0.0.1:$EXPECTED_PORT}"
EMAIL="${WANGH_E2E_EMAIL:-wangh-e2e@invalid.test}"
PASSWORD="${WANGH_E2E_PASSWORD:-}"

die() {
  printf 'candidate e2e: %s\n' "$*" >&2
  exit 1
}

[[ -f "$ENV_FILE" ]] || die "missing candidate env file: $ENV_FILE"
command -v docker >/dev/null 2>&1 || die "docker is required"
command -v npx >/dev/null 2>&1 || die "npx is required"
command -v flock >/dev/null 2>&1 || die "flock is required"

exec 9>"${TMPDIR:-/tmp}/wangh-e2e-${PROJECT}.lock"
flock -n 9 || die "another ${PROJECT} browser E2E run is active"

python3 - "$BASE_URL" "$EXPECTED_PORT" <<'PY'
from urllib.parse import urlparse
import sys

url = urlparse(sys.argv[1])
expected_port = int(sys.argv[2])
if (url.scheme, url.hostname, url.port) != ("http", "127.0.0.1", expected_port):
    raise SystemExit(
        f"candidate e2e: refusing any target except http://127.0.0.1:{expected_port}"
    )
PY

[[ "$PROJECT" != *open-webui* && "$WEBUI_CONTAINER" != *open-webui* ]] \
  || die "refusing a production-looking project or container"

# Keep the browser lane reproducible and offline-friendly. `npx` otherwise
# downloads an arbitrary Cypress release when the repository dependency is
# missing, which can silently change the suite or contact an external registry.
(cd "$ROOT_DIR" && npx --no-install cypress --version >/dev/null 2>&1) \
  || die "the repository Cypress dependency is not installed (run npm ci first)"

container_id="$(docker ps -q --filter "name=^/${WEBUI_CONTAINER}$")"
[[ -n "$container_id" ]] || die "candidate WebUI is not running"
labels="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}/{{index .Config.Labels "com.docker.compose.service"}}' "$WEBUI_CONTAINER")"
[[ "$labels" == "$PROJECT/webui" ]] || die "candidate container ownership check failed: $labels"

if [[ -z "$PASSWORD" ]]; then
  command -v openssl >/dev/null 2>&1 || die "openssl is required when WANGH_E2E_PASSWORD is unset"
  PASSWORD="$(openssl rand -base64 32)"
fi

cleanup_fixture() {
  docker exec -i \
    -e "WANGH_E2E_EMAIL=$EMAIL" \
    "$WEBUI_CONTAINER" python - <<'PY'
import os

from open_webui.internal.db import get_db_context
from open_webui.models.agents import Agents
from open_webui.models.chats import Chats
from open_webui.models.projects import Project
from open_webui.models.users import Users

email = os.environ["WANGH_E2E_EMAIL"].strip().lower()
if email != "wangh-e2e@invalid.test":
    raise SystemExit("candidate e2e: refusing to clean a non-candidate test user")

with get_db_context() as db:
    user = Users.get_user_by_email(email, db=db)
    if user is None:
        raise SystemExit(0)
    Agents.delete_user_data(user.id, db=db)
    if not Chats.delete_chats_by_user_id(user.id, db=db):
        raise SystemExit("candidate e2e: could not clean test chats")
    db.query(Project).filter(Project.user_id == user.id).delete(
        synchronize_session=False
    )
    db.commit()
PY
}

trap cleanup_fixture EXIT
cleanup_fixture

# Password text travels only through the candidate container environment and
# the Cypress process. Neither command prints it or stores it in this script.
docker exec -i \
  -e "WANGH_E2E_EMAIL=$EMAIL" \
  -e "WANGH_E2E_PASSWORD=$PASSWORD" \
  "$WEBUI_CONTAINER" python - <<'PY'
import json
import os
from decimal import Decimal
from pathlib import Path

from open_webui.internal.db import get_db_context
from open_webui.models.access_grants import AccessGrants
from open_webui.models.auths import Auth, Auths
from open_webui.models.credits import Credits, SetCreditForm, SetCreditFormDetail
from open_webui.models.models import Model
from open_webui.models.users import User, Users
from open_webui.utils.auth import get_password_hash

email = os.environ["WANGH_E2E_EMAIL"].strip().lower()
password = os.environ["WANGH_E2E_PASSWORD"]
if email != "wangh-e2e@invalid.test":
    raise SystemExit("candidate e2e: refusing a non-candidate test email")

with get_db_context() as db:
    user = Users.get_user_by_email(email, db=db)
    if user is None:
        created = Auths.insert_new_auth(
            email=email,
            password=get_password_hash(password),
            name="WangH Candidate E2E",
            profile_image_url="/user.png",
            role="user",
            db=db,
        )
        if created is None:
            raise SystemExit("candidate e2e: could not create test user")
    else:
        auth = db.query(Auth).filter(Auth.id == user.id).with_for_update().first()
        if auth is None:
            raise SystemExit("candidate e2e: test user has no auth row")
        auth.password = get_password_hash(password)
        auth.active = True
        if user.role == "pending":
            user.role = "user"

    user = db.query(User).filter(User.email == email).with_for_update().one()
    settings = dict(user.settings or {})
    ui = dict(settings.get("ui") or {})
    ui["version"] = json.loads(Path("/app/package.json").read_text())["version"]
    settings["ui"] = ui
    wangh = dict(settings.get("wangh") or {})
    wangh["reasoning_efforts"] = {}
    wangh["agent_modes"] = {"default": "minimal", "items": {}}
    settings["wangh"] = wangh
    user.settings = settings
    db.commit()

    # The disposable ordinary user must be able to exercise every active
    # administrator-managed model. Restored grants can name user ids from the
    # source candidate, so relying on them would silently reduce this protocol
    # matrix to whichever models happen to be public.
    for (model_id,) in db.query(Model.id).filter(Model.is_active.is_(True)).all():
        AccessGrants.grant_access(
            "model",
            model_id,
            "user",
            user.id,
            "read",
            db=db,
        )

# The candidate account is intentionally isolated from production billing.
# Reset it before every run so the negative-balance admission test cannot make
# unrelated browser coverage fail after earlier model smoke calls spend credit.
Credits.set_credit_by_user_id(
    SetCreditForm(
        user_id=user.id,
        credit=Decimal("1000"),
        detail=SetCreditFormDetail(
            api_path="candidate-e2e",
            api_params={"reason": "candidate browser fixture reset"},
        ),
    )
)
PY

cd "$ROOT_DIR"
CYPRESS_BASE_URL="$BASE_URL" \
  CYPRESS_WANGH_E2E_EMAIL="$EMAIL" \
  CYPRESS_WANGH_E2E_PASSWORD="$PASSWORD" \
  CYPRESS_WANGH_E2E_PORT="$EXPECTED_PORT" \
  npx --no-install cypress run --spec cypress/e2e/wangh-candidate.cy.ts
