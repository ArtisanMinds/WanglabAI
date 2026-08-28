# Production data boundaries

This repository is allowed to change application code and disposable test
containers. It is not allowed to delete, replace, truncate, or restore over
production user data.

## Never modify

- The bind-mounted production database at `/home/SATA/WanglabAI/postgres-data`.
- Any row in the production `openwebui` database that already exists.
- `/home/wanglab/member/openwebui-backups/openwebui-20260816_221142.dump`.
- `/home/wanglab/recovery-20260828/live-snapshots/openwebui-live-20260828.dump`.
- `/home/wanglab/recovery-20260828/wal-recovered/`.
- `/home/wanglab/recovery-20260828/wal-fpw/`.
- `/home/wanglab/recovery-20260828/sdb4-journal-20260828.bin`.
- `/home/wanglab/recovery-20260828/sdb4-post-delete.cow`.
- `/home/wanglab/recovery-20260828/forensic-pgdata/`.

## Current recovery status

Database recovery is stopped. No recovery SQL, migration, restore, or repair
operation is authorized against production or the development database. The
recovery script in this repository is retained as an audit artifact only and
must not be run against a live service.

## Development database policy

There is exactly one persistent development/RC database, initialized from the
approved backup. The current canonical stack is the existing `wanglabai-rc13`
Compose project on `127.0.0.1:9900`, using its existing WebUI, PostgreSQL,
Redis, workspace, and state volumes. Every RC reuses that database and volume.
Do not create per-RC backups, per-test databases, or automatic reset/restore steps.
Only an explicitly approved maintenance operation may reset this one
development database, and it must be preceded by a separate copy outside the
protected paths.

## New API boundary

New API is upstream-only. WanglabAI may issue ordinary model/provider requests
and read response usage, cost, and errors. It must not write New API tables or
configuration, change balances/prices/keys, run migrations, import data, or
perform cleanup. Local billing estimates and provider-side data mutation are
out of scope.

| Resource | Allowed | Forbidden |
|---|---|---|
| Production WebUI/DB/Redis and port `3001` | health/status observation | restart, migration, SQL, restore, reset, cleanup, volume changes |
| Production data paths | none | read, write, copy, move, delete, chmod, ownership changes |
| New API and its DB/Redis | candidate inference requests and returned values | admin/config/database access, balance/price/key changes, migration, import, delete |
| Canonical RC stack and port `9900` | code, tests, candidate data | production mounts, new RC database/backup |

## Disposable cleanup

Only stopped containers, dangling image layers, build caches, and generated
reports outside the protected paths may be removed. A named image, a running
container, a database volume, a dump, WAL, forensic image, or user upload is
never a cleanup candidate without a separate explicit approval.

The RC.15 test stack on port 9900 is isolated from production. Future RCs reuse
the same development stack and database; they must not be used as a source or
target for production recovery.
