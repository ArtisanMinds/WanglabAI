# WanglabAI Production

- Release: `0.6.7-20260914-072143`
- DSH worker: `0.6.7-20260914-070030`
- Executor runtime: `0.6.7-20260914-070030`
- URL: `https://seuai.chat`
- Host port: `3001`
- Compose project: `wanglabai`
- Persistent data: `/home/SATA/WanglabAI/production`
- Workspace: `/home/SATA/WanglabAI/wanglab-harness`
- Latest backup: `/home/SATA/WanglabAI/backups/production-0.6.1-20260911`

Run from the repository root:

```bash
docker compose --env-file wangh/deploy/production/.env -f wangh/deploy/production/compose.json up -d
```

The backup contains a PostgreSQL custom dump, uploaded/generated files, native
worker histories, workspace files, and private deployment configuration.
It is complete only when `COMPLETE.json` exists. It was taken online; database
and mutable file timestamps may differ. Keep backup permissions private.

The current source tree and its lockfiles are the build inputs. Development
dependencies and generated test/build outputs can be reinstalled or rebuilt.
Do not use Compose `--remove-orphans`; another service shares the project label.

The runtime overlay Dockerfile uses the current release images as its dependency
bases. Bootstrap a new release with explicit `WORKER_RUNTIME_IMAGE`,
`EXECUTOR_RUNTIME_IMAGE`, and `WEBUI_RUNTIME_IMAGE` build arguments before
removing obsolete image tags.

Subagents default off, including existing conversations and custom modes.
The Extensions switch controls startup, follow-up, and delegated workflows;
ordinary tools and inspection remain available. Conversation Files in the
workspace manager does not accept uploads; composer and folder uploads retain
their existing destinations. This release preserves the user-edited version notes.

`WANGLAB_MODEL_REASONING_OVERRIDES` declares channel-specific reasoning levels
by native provider/model ID. The model picker and request adapter share these
declarations; other models inherit the installed Pi catalog.

During maintenance, `python -m open_webui.utils.repair_chat_files` reports
historical attachment links and orphan candidates. `--apply` backfills the links
and queues orphan cleanup after a current backup. It preserves chats and drafts;
uncertain native-fork attachments are reported for a separate audit.

`Dockerfile.runtime` packages WebUI, Worker and Executor code over the preceding
production runtime and installs the pinned Data Charts Python dependencies. Build the
DSH libraries and web bundle, then deploy the CLI with pnpm into a standalone
directory using the same flags as the root Dockerfile:

```bash
pnpm --config.inject-workspace-packages=true --config.dangerously-allow-all-builds=true deploy --filter @deepseek-ai/dsh --prod <directory>
```

Run this command from `wangh/dsh`. The injected deployment includes the vendored
dependencies inside the output; legacy deployment leaves links to the checkout.
Pass that directory as `--build-context dsh-artifacts=<directory>`
when building the `dsh-worker` target. The `executor` target needs no extra
context. The `webui` target uses the root `npm run build` output through
`--build-context web-artifacts=./build`. Pass the same `BUILD_VERSION` and
`BUILD_HASH` to every target and `APP_BUILD_HASH` to the WebUI build.
The generated `webui-build.json` records that frontend identity; packaging
rejects missing metadata, `dev-build`, or a different backend identity.
The root Dockerfile includes the same Data Charts requirements. Other runtime
dependency changes use that complete image build.
