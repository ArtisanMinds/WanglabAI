# WanglabAI Production

This file describes how production is built and operated today. Per-release
narratives are no longer kept here; use `git log -- wangh/deploy` for history
and `VERSION_NOTES.md` (user-owned) for release notes.

- URL: `https://seuai.chat` (intranet entry `https://10.201.2.89:3000`)
- Host port: `3001`; Compose project: `wanglabai`
- Current images: see `compose.json` (`wanglabai`, `wanglabai-dsh-worker` x4,
  `wanglabai-executor`)
- Persistent data: `/home/SATA/WanglabAI/production`
- Workspaces: `/home/SATA/WanglabAI/wanglab-harness`
- Backups: `/home/SATA/WanglabAI/backups/`
- Build evidence: `/home/wanglab/.cache/wanglabai/builds/<release>`

## Before every build

```bash
.venv/bin/python wangh/deploy/preflight.py          # dependency chain, lockfile, versions
python3 wangh/deploy/sync-wangh-upstreams.py check  # lock and overlay hashes
```

`preflight.py` fails when a DSH plugin used by `wangh/runtime/wanglab.patch.yml`
or a web-app preset is not deployable from the runtime closure
(`wangh/dsh/python/sdk-runtime/package.json`), when the pnpm lockfile is stale
for `--frozen-lockfile`, when WebUI sources import a `wangh/dsh` file that the
`web-build` stage does not copy, or when Dockerfile `BUILD_VERSION` defaults
disagree with `package.json`. Fix these in source; do not patch images.

## Images

The root `Dockerfile` builds every target from the checked-in source trees:

| Target | Contents |
| --- | --- |
| `dsh-worker` | DSH runtime closure (`pnpm deploy --filter dsh-python-runtime-closure`), gateway, bundled skills |
| `executor` | Open Terminal from `wangh/open-terminal`, browser, Data Charts requirements |
| `wanglab` | WebUI backend + frontend build, Terminals from `wangh/terminals` with Wanglab backend/proxy |

Pass the same `BUILD_VERSION` and `BUILD_HASH` to every target and
`APP_BUILD_HASH` to the WebUI build; packaging rejects `dev-build` or a
frontend/backend identity mismatch (`webui-build.json`).

DSH build inside `wangh/dsh`:

```bash
pnpm install --frozen-lockfile
DSH_CLIENT_TITLE=WanglabAI pnpm run build
pnpm --config.inject-workspace-packages=true --config.dangerously-allow-all-builds=true \
  deploy --filter dsh-python-runtime-closure --prod <directory>
```

Deploying only the CLI omits Host capability peers that dynamically loaded
plugins need, even when `dsh --version` succeeds. A plugin added to the runtime
patch must also be added to the closure manifest (preflight enforces this).

The Worker entrypoint supplies the non-secret `WANGLAB_DSH_CATALOG_ONLY`
marker to DSH so managed model routes remain visible in the native catalog.
It grants no relay access: inference still needs WangH admission and the
resulting run-scoped credential. The isolated Worker smoke covers catalog
enumeration and model selection without issuing a provider request.

Embedded pages and `remoteAccess/follow` use the same non-owner access snapshot,
limited to existing WangH capabilities and that chat's owned Session identities.
The BFF replaces the Worker's initial owner snapshot before Client code loads;
the live stream keeps the native idle lifetime and reconnection behavior.

`Dockerfile.runtime` is the fast path: it overlays WebUI, Worker and Executor
code onto existing runtime images. Pass explicit `WORKER_RUNTIME_IMAGE`,
`EXECUTOR_RUNTIME_IMAGE`, `WEBUI_RUNTIME_IMAGE` and `BUILD_VERSION`; its
defaults are historical. A DSH dependency update can use this path only with a
complete, newly deployed pnpm runtime closure: the Worker removes the inherited
`/opt/dsh-runtime` before copying the replacement, so old and new modules cannot
mix. A Node requirement change also needs an explicitly pinned Node overlay,
with its exact version, native-module loading and real Loader startup verified
inside the resulting image. OS, native ABI and Python dependency changes need
the full Dockerfile build unless a separately pinned overlay has been verified
for those changes. A successful `dsh --version` alone is insufficient.

For a compatible DSH upgrade, capture the running Workers' advertised browser
URLs before replacing them. For each subsequent release in the same browser
compatibility period (including 0.2.3 after 0.2.2-rc.1), first copy the archive
already published by WebUI:

```bash
docker cp wanglabai-webui:/opt/wangh/dsh-static-archive /path/to/previous-dsh-static-archive
```

Pass that directory with `--previous-archive` in the following capture command;
omit this option only for the first release of the compatibility period:

```bash
python3 wangh/deploy/production/archive-dsh-static.py \
  --previous-archive /path/to/previous-dsh-static-archive \
  --worker-container wanglabai-dsh-worker-1 \
  --worker-container wanglabai-dsh-worker-2 \
  --worker-container wanglabai-dsh-worker-3 \
  --worker-container wanglabai-dsh-worker-4 \
  --output /path/to/dsh-static-archive
python3 wangh/deploy/production/archive-dsh-static.py \
  --output /path/to/dsh-static-archive --check
```

Pass `--build-context dsh-static-archive=/path/to/dsh-static-archive` when
building either the full WebUI target or the runtime overlay. Both retain the same
authenticated archive. The image build verifies every blob's
SHA-256. The archive contains exact startup combos, individual browser
factories, lazy chunks, maps, and hashed DSH web assets; it excludes Node
factories and runtime dependencies. Existing archive inputs are hash-verified
and unioned with current captures, so a new manifest retains pages from earlier
releases. Sources disagreeing on the same exact URL stop capture and produce a
conflict record with both hashes. Old HTML and boot graphs remain
beside the archive as browser acceptance evidence, outside the image context.

The BFF serves retained bytes after its existing user authentication, from
`/opt/wangh/dsh-static-archive` (`DSH_STATIC_ARCHIVE_DIR` can override this for
local acceptance). Both the path and raw query must match; misses retain the
current upstream route. Archives stay outside public `/app/build` and do not
keep an old Worker running. Keep the retained URLs and their wire adapter
together throughout the browser compatibility period. Remove old entries only
when an upgrade explicitly ends their wire compatibility, changes the Svelte
compatibility identity, and handles the affected pages' refresh. Replacing an
archive requires restarting WebUI.

Executor images: new Executors use the new image; running ones switch on idle
replacement. Adding executor environment variables makes running Executors
non-adoptable, so avoid it unless a full Executor rotation is intended.

The 0.2.3 runtime uses a separate subprocess control stream for Work workflows.
Build Executor with the same DSH artifacts as Worker: the runtime Dockerfile's
`executor` target also needs `--build-context dsh-artifacts=/path/to/deployed-runtime`.
It installs Node 24.22.3 and the upstream standalone PTC `process.js` under the
same `/opt/dsh-runtime/node_modules/@deepseek-ai/dsh-ptc-runtime-node` path;
`wanglab.patch.yml` selects that bootstrap through DSH's existing launch setting.
An Executor from before this protocol update must be refreshed in the authorized
idle window before these new terminal or workflow operations are used. Use the
existing Terminals refresh operation without resetting its workspace storage.

## Deploy

```bash
docker compose --env-file wangh/deploy/production/.env -f wangh/deploy/production/compose.json up -d
```

- Never use `--remove-orphans`; another service shares the project label.
- Scheduled deployments use `update-when-idle.py` against this directory’s
  canonical `compose.json`; update it to the selected release before starting
  the helper. Cached Compose copies are release evidence only. Its defaults: no user
  activity for 180 s, no active runs or unfinished jobs, no running Worker
  sessions, three idle observations plus a final recheck. Only an explicit
  user request may relax this (`--conversations-only`).
- For a WebUI-only release, use `--webui-only` and record the running Worker
  image and its `build_hash` under `images.worker` in `release.json`. The
  updater checks all four Workers for idle and health. It replaces only WebUI
  and uses the release directory's `compose.previous.json` for rollback.
- Validate with `smoke-worker.py` / `smoke-executor.py` and
  `check-client-artifacts.mjs <deployed runtime>` before marking a build releasable.

When changing Library tool schemas, run the Worker smoke check with both candidate
images. Set `WEBUI_IMAGE` and `WORKER_IMAGE` to those image tags and run the
following command from the repository root.

```bash
set -o pipefail
docker run --rm --network none --entrypoint python "$WEBUI_IMAGE" -c '
import json
from open_webui.utils.library.tools import dsh_library_tools
from open_webui.utils.library.writing_tools import dsh_writing_tools
capability = {
    "token": "isolated-smoke-token",
    "runId": "isolated-smoke-run",
    "endpoint": "http://127.0.0.1:9/internal/v1/tools/execute",
}
print(json.dumps([*dsh_library_tools(capability), *dsh_writing_tools(capability)]))
' | docker run --rm -i --network none --entrypoint python \
  --mount "type=bind,src=$PWD/wangh/deploy/production/smoke-worker.py,dst=/tmp/smoke-worker.py,readonly" \
  "$WORKER_IMAGE" /tmp/smoke-worker.py --library-tools-stdin
```

The smoke check registers the full WebUI-generated schema through
`session/setTools` and reports the enabled names in `registered_library_tools`.

For a release without a database migration, omit the release record's
`migration` field. Migration and plugin releases use `compose.previous.json`
from the release directory for automatic Compose rollback. Capture it from the
currently deployed canonical configuration before updating `compose.json`.
For a new Alembic revision, set `previous_revision` in the migration record so
automatic image rollback requires the database to still report the prior
revision. Keep the previous image IDs with the release evidence, and provide an
explicit recovery procedure for failed health checks.
Before the new DSH runtime writes session logs, recovery can restore those
previous images and configuration. After rc.1 writes a newer log generation,
the alpha runtime is not guaranteed to read it. Prefer a forward fix; restoring
an earlier consistent data snapshot requires explicit authorization and an
account of the writes that would be lost. Record recovery commands and outcomes
after execution.

## Configuration invariants

- `ENABLE_ADMIN_CHAT_ACCESS=false`, `ENABLE_ADMIN_EXPORT=false`: administrators
  cannot read other users' conversations; users keep access to their own.
- The CORS origin list must contain every browser entry; Socket.IO rejects
  WebSocket origins not in it.
- Redis coordinates websockets/tasks; WebUI runs 8 Uvicorn workers.
- Resource budget: 128 GiB memory and 32 cores in total. Executor ceilings come
  from `AGENT_USER_MEMORY_BYTES`; `AGENT_SHARED_MEMORY_BYTES` is a configured
  budget, not telemetry. The four Workers have their own Compose limits.
- `WANGLAB_MODEL_REASONING_OVERRIDES` declares per-channel reasoning levels by
  native provider/model id; Responses routes using xAI tools must declare
  `catalogProvider: xai`.

## Backups and maintenance

- A backup contains a PostgreSQL custom dump, uploads, Worker histories,
  workspaces and private deployment configuration. It is complete only when
  `COMPLETE.json` exists. Keep permissions private.
- `python -m open_webui.utils.repair_chat_files` reports attachment links and
  orphan candidates; `--apply` only after a current backup.
- Remove an image only after checking every container image reference; keep the
  current release and one rollback pair.

### Restore verified Library translations

After the unified release is healthy, run the following preview from the repository root for *Teaching robots to build simulations of themselves*. The plan pins the original paper `288dc602-ebe7-4932-864b-c5d8290fb7ed`, the group reading copy `de1f8579-8a28-4055-9ee4-c242cede42cc`, their active publication, the PDF hash and current source version, and the three original guide page receipts.

```bash
docker exec -i -e ENABLE_DB_MIGRATIONS=false wanglabai-webui \
  python -m open_webui.utils.library.translation_repair \
  < wangh/deploy/acceptance/translation-repair-robots.json
```

The preview lists each paper's five target blocks as `pending` or `already_present`. The PDF and both saved texts must agree on page 1 citations `1–4`, `5`, and `6,7` plus `8,9` in the third paragraph, page 7 citations `32` and `33`, and page 8 citation `34`. The supplied plan binds the distinct source block IDs for each copy to the same five cached region IDs. The command uses the saved crop draft and the original PDF, with no model request.

```bash
docker exec -i -e ENABLE_DB_MIGRATIONS=false wanglabai-webui \
  python -m open_webui.utils.library.translation_repair --apply \
  < wangh/deploy/acceptance/translation-repair-robots.json
```

Save the preview and apply JSON with the release evidence. For the audited state, the first apply inserts 10 translations in one transaction. Run the same apply again and confirm `inserted: 0`, with five `already_present` blocks for each paper. Reload both readers and check pages 1, 7 and 8. The command writes only missing translation rows for these two records. It leaves the frozen publication, existing translations, source blocks and task history intact.

## Library TeX compiler and English proofreading

Build the isolated compiler on each Docker host used by WebUI and the proofreading image on the control plane host. Run from the project root.

```bash
docker buildx build --load -t wanglabai-library-tex:0.10.1-tl2024-compile ./wangh/runtime/library-tex
python3 wangh/runtime/library-tex/check_templates.py wanglabai-library-tex:0.10.1-tl2024-compile
docker buildx build --load -t wanglabai-library-languagetool:0.10.1-lt6.6 ./wangh/runtime/library-languagetool
```

The control plane starts the TeX broker when `LIBRARY_TEX_BROKER_SOCKET` is set. WebUI uses this socket to request compilation and SyncTeX in `LIBRARY_TEX_IMAGE`. Each job runs in a network-disabled container with a read-only root filesystem and a 4 GiB temporary filesystem. The compile deadline is 300 seconds, with ceilings of 8 CPUs, 16 GiB of memory and 512 processes per job.

WebUI stages saved source chunks in a job directory allocated by the TeX service under `LIBRARY_TEX_STAGING_DIR`. Production uses the same absolute path on the host and inside the control plane, under the existing SATA harness bind. The service owns each job directory and grants WebUI write access to the source and output subdirectories. The compiler reads the sources through a read-only mount, then writes the PDF to the job's output directory. WebUI streams the PDF and its preview key. Closing the PDF preview releases its browser URL, and saving to a bookshelf or sharing uses the existing Library upload workflow.

Add the optional `plugins` object to `release.json` when a scheduled release
updates the TeX image, LanguageTool, ONLYOFFICE, or the host runtime. Each entry is optional.
Use the image name from canonical Compose and the full `Id` from `docker image
inspect` for each image entry.

```json
{
  "plugins": {
    "languagetool": {"name": "wanglabai-library-languagetool:0.10.2-lt6.8", "id": "sha256:<full image ID>"},
    "onlyoffice": {"name": "wanglabai-onlyoffice:9.2.1-fonts.7", "id": "sha256:<full image ID>"},
    "tex": {"name": "wanglabai-library-tex:0.10.2-tl2025.1", "id": "sha256:<full image ID>"},
    "host_runtime": true
  }
}
```

With `host_runtime: true`, the updater calls `bash stage/host-runtime.sh
activate` from the release directory after the final idle check. The hook
must check host readiness before it returns. It has 600 seconds per invocation.
For each of `languagetool` and `onlyoffice` present, the updater starts the service in the
same `up --no-deps --wait` as WebUI and the four workers, then checks its running
image ID and health. With `tex`, it checks the running WebUI's
`LIBRARY_TEX_IMAGE` and resolves it to the pinned local image ID.

Successful plugin checks are saved in `verification.production_plugins` in
`release.json`. On failure the updater attempts the staged `rollback` hook
and the previous Compose restore independently. The `host_runtime_rollback`
and `rollback` fields in `idle-update-status.json` record their outcomes.

WebUI posts an authorized, saved TeX file to `LIBRARY_TEX_PROOFREADING_URL`.
WebUI and the proofreading container share a private Compose network. The
Python health endpoint checks the Java service on the container's loopback
interface. After cutover, use a disposable writing project to check that an
English agreement error produces a suggestion on the matching source span.
