# WanglabAI project rules

These rules are mandatory for every development, test, build, and deployment
action in this repository.

## Data boundary (absolute)

Production is read-only. Never open a write connection, run a migration, or
change, delete, move, truncate, restore, vacuum, or replace any production
resource:

- `/home/SATA/WanglabAI/postgres-data`
- `/home/SATA/WanglabAI/openwebui-data`
- container `open-webui` (production, port `3001`)
- container `open-webui-postgres` (production)
- container `open-webui-redis` (production)
- New API (`new_api`, `new_api_postgres`, `new_api_redis`, port `4433`)

The New API is an upstream billing/model service. WanglabAI may send normal
provider requests and read their responses, but must not mutate its database,
configuration, balances, prices, keys, or stored records. Do not run New API
migrations, SQL, admin writes, imports, or cleanup commands.

## One development database

All development and RC testing uses one persistent, non-production database
created from the single approved backup. The canonical stack is the existing
`wanglabai-rc13` Compose project (`wanglabai-rc13-webui`, port `9900`, and the
`wanglabai-rc13-postgres` volume). New RC tags reuse that database and volume;
they must not create another backup copy, database container, or database
volume. A test may reset only that one development database after an explicit,
documented approval; never reset it automatically during a build or test.

The approved backup and forensic evidence are immutable. Do not delete or
rewrite them:

- `/home/wanglab/member/openwebui-backups/openwebui-20260816_221142.dump`
- `/home/wanglab/recovery-20260828/live-snapshots/openwebui-live-20260828.dump`
- `/home/wanglab/recovery-20260828/wal-recovered/`
- `/home/wanglab/recovery-20260828/wal-fpw/`
- `/home/wanglab/recovery-20260828/sdb4-journal-20260828.bin`
- `/home/wanglab/recovery-20260828/sdb4-post-delete.cow`
- `/home/wanglab/recovery-20260828/forensic-pgdata/`

Database recovery is stopped. Do not execute recovery/restore SQL against any
database, including the production database. The historical recovery helper is
kept only as an audit artifact and must remain read-only.

## Safe work

Application code, tests, documentation, and disposable build output may be
changed in this checkout. Candidate containers and images may be rebuilt only
when their names, ports, volumes, and networks are explicitly development
scoped. Never use `docker system prune`, `docker compose down -v`, `rm -rf`,
`git reset --hard`, or `git checkout --` for cleanup. Never delete a user
upload, chat, folder, workspace, or terminal state as part of cleanup.

Before any command that could contact a service, verify its container/project,
port, volume, and database URL. If the target is not unambiguously the single
development stack, stop and do not run it.

## Immutable target matrix

| Target | Allowed | Forbidden |
|---|---|---|
| Production WebUI/DB/Redis (`open-webui`, `open-webui-postgres`, `open-webui-redis`, port `3001`) | health/status observation only | migrations, SQL writes, restores, resets, restarts, volume changes, cleanup |
| Production files (`/home/SATA/WanglabAI/postgres-data`, `/home/SATA/WanglabAI/openwebui-data`) | none | read, write, copy, move, delete, chmod, ownership changes |
| New API (`new_api`, `new_api_postgres`, `new_api_redis`, port `4433`) | ordinary inference request and its returned response when explicitly testing a candidate | database/admin/config access, migrations, balance/price/key changes, imports, deletes, cleanup |
| Development RC (`wanglabai-rc13`, port `9900`) | application code, tests, and normal candidate data operations | attaching production paths or New API storage; creating another RC database |
| Approved backup/forensics | checksum and metadata observation | restore, rewrite, deletion, pruning, or using as a live writable mount |

“Ordinary inference request” means a provider call whose result is returned to
the candidate; it does not grant access to New API administration or storage.
All billing, price, usage, and model identity values must come from the New API
response and are not locally rewritten.
