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

`Dockerfile.runtime` is the fast path: it overlays WebUI, Worker and Executor
code onto existing runtime images. Pass explicit `WORKER_RUNTIME_IMAGE`,
`EXECUTOR_RUNTIME_IMAGE`, `WEBUI_RUNTIME_IMAGE` and `BUILD_VERSION`; its
defaults are historical. Dependency changes need the full Dockerfile build.

Executor images: new Executors use the new image; running ones switch on idle
replacement. Adding executor environment variables makes running Executors
non-adoptable, so avoid it unless a full Executor rotation is intended.

## Deploy

```bash
docker compose --env-file wangh/deploy/production/.env -f wangh/deploy/production/compose.json up -d
```

- Never use `--remove-orphans`; another service shares the project label.
- Scheduled deployments use `update-when-idle.py` with its defaults: no user
  activity for 180 s, no active runs or unfinished jobs, no running Worker
  sessions, three idle observations plus a final recheck. Only an explicit
  user request may relax this (`--conversations-only`).
- Validate with `smoke-worker.py` / `smoke-executor.py` and
  `check-client-artifacts.mjs <deployed runtime>` before marking a build releasable.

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
