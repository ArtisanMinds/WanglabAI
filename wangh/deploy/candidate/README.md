# WanglabAI candidate

This stack is a disposable candidate deployment. It is deliberately separate
from the production `open-webui` container, port `3001`, volumes, network, and
Compose project. The only host port it publishes is `127.0.0.1:9876`.

## Start

Build the three runtime targets. The WebUI image contains only the OpenWebUI
control plane and Terminals orchestrator, the DSH image contains the native DSH
runtime and authenticated gateway, and the executor image contains OpenTerminal
plus the filesystem/process gateway:

```bash
BUILD_TAG="0.6.0-rc.25-$(date +%Y%m%d-%H%M%S)"
docker build --progress=plain -f Dockerfile --target wanglab \
  -t "wanglabai:${BUILD_TAG}" \
  --build-arg BUILD_HASH="$(git rev-parse HEAD)" \
  --build-arg BUILD_VERSION="$(node -p "require('./package.json').version")" .
docker build --progress=plain -f Dockerfile --target dsh-worker \
  -t "wanglabai-dsh-worker:${BUILD_TAG}" \
  --build-arg BUILD_HASH="$(git rev-parse HEAD)" \
  --build-arg BUILD_VERSION="$(node -p "require('./package.json').version")" .
docker build --progress=plain -f Dockerfile --target executor \
  -t "wanglabai-executor:${BUILD_TAG}" \
  --build-arg BUILD_HASH="$(git rev-parse HEAD)" \
  --build-arg BUILD_VERSION="$(node -p "require('./package.json').version")" .
```

The candidate boots four DSH worker shards. A worker is a multi-session DSH
service, not a user process: the same four hot processes
serve 500-1,000 registered accounts with 20 or more users routinely online.
Rendezvous hashing chooses a worker only on a session's first admission; WangH
then persists that assignment, so account creation and cold conversations add
no processes. Each worker has its own persistent DSH state volume and contains
no user HOME or workspace. The WebUI admits up to 64 concurrent runs by default,
leaving headroom above that normal online population, while each user remains
limited to four concurrent top-level runs. The separate four-job limit applies
inside those runs to DSH background jobs and Terminal/tool PTYs. Increase the
global admission limit or deploy additional stateful shards from measured peak
active turns, not from the registered-user count; existing sessions stay on
their recorded shard until a separate durable migration mechanism exists.

Authentication and ordinary model chat do not provision a user container. The
first filesystem, Shell, or UI Terminal operation lazily creates one temporary
executor container for that actively executing user. It does not contain DSH.
The user's conversations reuse it while active, and server-derived
per-chat or per-project cwd paths keep their files separate. The executor runs
only OpenTerminal and the capability gateway, then is removed after 30 idle
minutes without deleting HOME or workspace data. Therefore 1,000 accounts do not
mean 1,000 containers: only users currently using execution capabilities occupy
an executor. The browser publishes only the WebUI port; DSH, Terminals, and
executor listeners remain on the candidate Docker network.

Prepare a private workspace mount and candidate cgroup on the host. The mount
must be XFS with project quotas for the enforced 2 GiB limit:

```bash
sudo wangh/runtime/setup-workspace-pool.sh \
  /home/SATA/WanglabAI/wanglab-harness-candidate.img \
  /home/SATA/WanglabAI/wanglab-harness-candidate 50G
sudo wangh/runtime/setup-resource-pool.sh wanglabai-candidate-harness 16 32G
```

With `CANDIDATE_REQUIRE_SATA=true`, startup fails closed unless the user's
`homes` and `workspaces` roots are on the same `/home/SATA` XFS mount
with `pquota` or `prjquota`; it never falls back to a Docker-root directory for
user quota data. The default `CANDIDATE_AGENT_QUOTA_SCOPE=user-persistent`
assigns one XFS project id per user across both roots, so the 2 GiB hard limit
covers HOME/XDG caches and workspace files together. Shared DSH state stays in
the four worker volumes and is never mounted into an executor. Set the
scope to `workspace` only when the product wording and UI intentionally mean a
workspace-only limit.

Copy `.env.example` to `.env`, replace every `replace-with-...` value, including
the shared DSH worker key, with an independent random secret, and set
`CANDIDATE_NEW_API_KEY` to a candidate New API token. Then validate and start
only the candidate project. The default New API endpoint is the host-published
`http://host.docker.internal:4433/v1`; override `CANDIDATE_NEW_API_BASE_URL`
when New API is on another private network. Web search uses the DSH worker's
provider-neutral retrieval plugin and does not require a second model setting:

```bash
cp wangh/deploy/candidate/.env.example wangh/deploy/candidate/.env
docker compose --project-name wanglabai-candidate \
  --file wangh/deploy/candidate/compose.yaml \
  --env-file wangh/deploy/candidate/.env config --quiet
docker compose --project-name wanglabai-candidate \
  --file wangh/deploy/candidate/compose.yaml \
  --env-file wangh/deploy/candidate/.env up -d
```

For later candidate image updates, change `CANDIDATE_WEBUI_IMAGE`,
`CANDIDATE_DSH_IMAGE`, and `CANDIDATE_EXECUTOR_IMAGE` in `.env` to their matching
immutable tags and use the guarded rollout helper:

```bash
wangh/deploy/candidate/rollout.sh --dry-run
wangh/deploy/candidate/rollout.sh
```

The helper updates the four candidate DSH workers one at a time, waits for their
health, switches the candidate WebUI to the pool, and synchronizes the Terminal
policy to the same executor image. It refreshes only idle candidate executors
and never resets HOME or workspace data. During an announced candidate
maintenance window, `--refresh-all` also rolls active executors. The script
records the production image ID and 3001 mapping before the rollout and refuses
success if either changes.

Open `http://127.0.0.1:9876`. Do not use the root production Compose file,
`--project-name open-webui`, `docker compose down -v`, or a production volume.
The embedded Terminal service uses `TERMINALS_INSTANCE_NAMESPACE=wanglabai-candidate`;
its dynamically created containers, labels, and discovery queries are confined
to that namespace.

### Release preview

[`compose.rc13.yaml`](compose.rc13.yaml) is the long-lived release-preview identity
layer. RC.25 updates only its WebUI, four DSH workers, and lazy executor image;
the restored PostgreSQL database, Redis data, workspace root, and state volumes
remain attached to `wanglabai-rc13` on port `9900`:

```bash
RC13_DATA_DIR=/home/SATA/WanglabAI/wanglab-harness-rc13
RC13_XFS_QUOTA_DEVICE="$(findmnt -n -o SOURCE "$RC13_DATA_DIR")"
test -b "$RC13_XFS_QUOTA_DEVICE"
export RC13_XFS_QUOTA_DEVICE
RC13_WEBUI_IMAGE=wanglabai:0.6.0-rc.25-<build-timestamp> \
RC13_DSH_IMAGE=wanglabai-dsh-worker:0.6.0-rc.25-<build-timestamp> \
RC13_EXECUTOR_IMAGE=wanglabai-executor:0.6.0-rc.25-<build-timestamp> \
RC13_HOST_PORT=9900 \
RC13_AGENT_DATA_DIR="$RC13_DATA_DIR" \
docker compose --project-name wanglabai-rc13 \
  --file wangh/deploy/candidate/compose.yaml \
  --file wangh/deploy/candidate/compose.rc13.yaml \
  --env-file wangh/deploy/candidate/.env up -d
```

Resolve the device for every recreate instead of retaining a loop number from a
different preview. Loop assignments can change after a reboot; the WebUI must
see the backing device of the exact RC.13 XFS mount for project quotas to work.

The preview uses one explicit immutable image per runtime role and may share
the host New API endpoint, but it does not
share mutable candidate state. The override is not accepted by the
`9876` rollout, restore, or browser helpers; those scripts intentionally remain
bound to `wanglabai-candidate`. RC.25 is the only retained release preview and
replaces the image in the `9900` stack without creating another database or
release-preview namespace.

## Browser E2E

Run the candidate-only browser suite after the service is healthy:

```bash
wangh/deploy/candidate/run-e2e.sh
```

The helper refuses every URL except `http://127.0.0.1:9876`, verifies the
candidate Compose labels, and uses only `wangh-e2e@invalid.test` in the
candidate database. Existing test conversations and folders are retained; the
helper never deletes user data. It never reads a production user or password.
Supply `WANGH_E2E_PASSWORD` only when a stable candidate test password is
required; otherwise the helper generates one for that run. Cypress videos
remain under its normal local output directory.

RC.25 browser acceptance targets `http://127.0.0.1:9900` and verifies the
`wanglabai-rc13/webui` Compose labels before using the dedicated test account:

```bash
WANGH_E2E_TARGET=rc13 wangh/deploy/candidate/run-e2e.sh
```

### Initialize an isolated release model directory

An RC preview has its own database and must not point at another preview database
at runtime. When preparing a future isolated preview, copy only the safe model
metadata and provider protocol fields from the current preview. The destination
keeps its own New API endpoint and credential; users,
chats, projects, workspaces, terminal configuration, URLs, headers, and
source credentials are never copied. The importer retains only a model's
public `user:*:read` visibility; source-specific user and group grants are
discarded.

```bash
python3 wangh/deploy/candidate/seed-managed-model-catalog.py \
  --source wanglabai-rc13-webui \
  --target wanglabai-rc16-webui
```

The utility accepts only `wanglabai-candidate` or `wanglabai-rc*` Compose
WebUI containers and restarts only the target so its in-memory catalog refreshes.
It creates a non-login local catalog owner solely for the imported global model
rows. Re-running it updates that owner’s rows but does not overwrite a model
which a target administrator created locally.

## Restore the test dump

The restore helper defaults to
`/home/wanglab/member/openwebui-backups/openwebui-20260816_221142.dump`. It
validates the Compose project, container ownership, volume name, and port before
doing anything. It never stops a running container. Stop only the candidate
WebUI yourself, then explicitly confirm the candidate database recreation:

```bash
wangh/deploy/candidate/restore-db.sh --dry-run
wangh/deploy/candidate/restore-db.sh --confirm-candidate-reset
```

The script refuses production-looking names (`open-webui`, `3001`), rejects
unexpected Compose labels or volumes, and refuses to restore without the
confirmation flag. After loading the dump it rewrites the persistent Terminal
connection to the embedded `http://127.0.0.1:3000` endpoint with the candidate
policy, so a production Terminal URL from the dump is not reused. Start the
candidate WebUI with the same candidate-only Compose command above.

## Updating upstream source

`wangh/deploy/upstreams.json` records the upstream URL, locked commit, source
version, destination, tracking ref, Wanglab patch level, and checked-in overlay
patch for DSH, Terminals, and Open Terminal. Use the synchronization tool from
the repository root:

```bash
python3 wangh/deploy/sync-wangh-upstreams.py check
python3 wangh/deploy/sync-wangh-upstreams.py verify --offline
python3 wangh/deploy/sync-wangh-upstreams.py record --yes
python3 wangh/deploy/sync-wangh-upstreams.py dry-run --source dsh
python3 wangh/deploy/sync-wangh-upstreams.py update --source dsh --yes
```

`record` captures the current Wanglab overlay against the locked upstream
commit; it does not modify source directories or the lock. `dry-run` fetches
the tracking ref into the reusable cache, reports both the upstream target and
the local overlay hash, and never writes the checkout. `update` performs a
three-way merge, preflights every selected source, applies changes only after
all merges are clean, then writes the overlay record and compatibility metadata
before updating the source lock. A conflict or a concurrent destination edit aborts
before any selected source is changed. The synchronizer never reads from or
writes to `subproject/` or `agent-loop/`.

After an update, run the DSH and Terminal contract tests, rebuild the candidate
image, and repeat the isolation checks before any production rollout.
