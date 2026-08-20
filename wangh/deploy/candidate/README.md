# WanglabAI candidate

This stack is a disposable candidate deployment. It is deliberately separate
from the production `open-webui` container, port `3001`, volumes, network, and
Compose project. The only host port it publishes is `127.0.0.1:9876`.

## Start

Build one image containing the OpenWebUI control plane, DSH Agent runtime, and
Terminals orchestrator. The service role is selected at runtime with
`WANGLAB_ROLE`; no second Terminals image is needed:

```bash
docker build --progress=plain -f Dockerfile -t wanglabai \
  --build-arg BUILD_HASH="$(git rev-parse HEAD)" .
```

The candidate Compose file runs the WebUI, Terminals orchestrator, and WangH
local dispatcher together with `WANGLAB_ROLE=all`. Fresh runs are handed to
DSH directly inside the control-plane process; durable PostgreSQL run state is
scanned for queued or expired work after a restart. The Redis queue is used
only by deployments that enable the separate worker. Dynamically created user
containers still receive `WANGLAB_ROLE=agent` and remain isolated from the
control plane. The image is therefore complete without making user workspaces
share a process or quota.

After authentication, the control plane schedules a deduplicated warmup for
the user's private Agent container. This overlaps Docker/DSH startup with the
initial shell and model discovery requests; direct API clients still retain a
lazy warmup fallback. The browser and all server routes use the single
published WebUI port, while Terminal and DSH listeners stay on the internal
container network.

Prepare a private workspace mount and candidate cgroup on the host. The mount
must be XFS with project quotas for the enforced 2 GiB limit:

```bash
sudo wangh/runtime/setup-workspace-pool.sh \
  /home/SATA/WanglabAI/wanglab-harness-candidate.img \
  /home/SATA/WanglabAI/wanglab-harness-candidate 50G
sudo wangh/runtime/setup-resource-pool.sh wanglabai-candidate-harness 16 32G
```

With `CANDIDATE_REQUIRE_SATA=true`, startup fails closed unless the user's
`homes`, `state`, and `workspaces` roots are on the same `/home/SATA` XFS mount
with `pquota` or `prjquota`; it never falls back to a Docker-root directory for
user quota data.  The default `CANDIDATE_AGENT_QUOTA_SCOPE=user-persistent`
assigns one XFS project id per user across all three roots, so the 2 GiB hard
limit covers HOME/XDG caches, DSH state, and workspace files together.  Set the
scope to `workspace` only when the product wording and UI intentionally mean a
workspace-only limit.

Copy `.env.example` to `.env`, replace every `replace-with-...` value with a
random secret, set `CANDIDATE_NEW_API_KEY` to a candidate New API token, then
validate and start only the candidate project. The default New API endpoint is
the host-published `http://host.docker.internal:4433/v1`; override
`CANDIDATE_NEW_API_BASE_URL` when New API is on another private network:

```bash
cp wangh/deploy/candidate/.env.example wangh/deploy/candidate/.env
docker compose --project-name wanglabai-candidate \
  --file wangh/deploy/candidate/compose.yaml \
  --env-file wangh/deploy/candidate/.env config --quiet
docker compose --project-name wanglabai-candidate \
  --file wangh/deploy/candidate/compose.yaml \
  --env-file wangh/deploy/candidate/.env up -d
```

For later candidate image updates, change the three candidate image variables
in `.env` to the same immutable tag and use the guarded rollout helper:

```bash
wangh/deploy/candidate/rollout.sh --dry-run
wangh/deploy/candidate/rollout.sh
```

The helper updates only `wanglabai-candidate/webui`, waits for health, then
synchronizes the `wanglabai-candidate` Terminal policy to the same Agent image.
It refreshes only idle candidate Agent containers and never resets HOME, DSH
state, or workspace data. During an announced candidate maintenance window,
`--refresh-all` also rolls active candidate Agents. The script records the
production image ID and 3001 mapping before the rollout and refuses success if
either changes.

Open `http://127.0.0.1:9876`. Do not use the root production Compose file,
`--project-name open-webui`, `docker compose down -v`, or a production volume.
The embedded Terminal service uses `TERMINALS_INSTANCE_NAMESPACE=wanglabai-candidate`;
its dynamically created containers, labels, and discovery queries are confined
to that namespace.

## Browser E2E

Run the candidate-only browser suite after the service is healthy:

```bash
wangh/deploy/candidate/run-e2e.sh
```

The helper refuses every URL except `http://127.0.0.1:9876`, verifies the
candidate Compose labels, and creates or resets only
`wangh-e2e@invalid.test` in the candidate database. It never reads a
production user or password. Supply `WANGH_E2E_PASSWORD` only when a stable
candidate test password is required; otherwise the helper generates one for
that run. Cypress videos remain under its normal local output directory.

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
