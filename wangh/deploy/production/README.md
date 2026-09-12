# WanglabAI Production

- Release: `0.6.2-20260912-release`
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

`WANGLAB_MODEL_REASONING_OVERRIDES` declares channel-specific reasoning levels
by native provider/model ID. The model picker and request adapter share these
declarations; other models inherit the installed Pi catalog.

During maintenance, `python -m open_webui.utils.repair_chat_files` reports
historical attachment links and orphan candidates. `--apply` backfills the links
and queues orphan cleanup after a current backup. It preserves chats and drafts;
uncertain native-fork attachments are reported for a separate audit.

`Dockerfile.runtime` packages Worker and Executor code over the preceding
production runtime when system and Python dependencies are unchanged. Build the
DSH libraries and web bundle, then deploy the CLI with pnpm into a standalone
directory. Pass that directory as `--build-context dsh-artifacts=<directory>`
when building the `dsh-worker` target. The `executor` target needs no extra
context. Use the root Dockerfile when runtime dependencies change.
