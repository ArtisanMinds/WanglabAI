# Project rules

## Scope and reuse

- For every task, the main agent and subagents must first check the relevant existing work, including the normal user entry point, its implementation, and representative records or UI when names are involved. Reuse established names, labels, file naming functions, APIs, and workflows.
- Call the existing implementation directly when possible. When adaptation is needed, start from the existing implementation in this repository or an authorized subproject, copy it if necessary, and change only what the task requires. Do not rebuild existing functionality from scratch.
- Obtain the user's explicit authorization before writing a new implementation from scratch or introducing a new name or naming convention. Identify the existing work checked and the specific gap first.
- Product code covers OpenWebUI (`src/`, `backend/`, `agent-runtime/`), DSH (`wangh/dsh/` and its overlays), and Terminal (`wangh/terminals/`, `wangh/open-terminal/`, and related runtime overlays).
- Change root build files and `wangh/deploy/production/` only when needed to build or deploy these modules; preserve their integration.
- `subproject/` is authorized for reuse. Search only the relevant local code, reuse and localize suitable implementations, and follow existing patterns instead of creating duplicates.
- OpenMausBot (`subproject/OpenMausBot/`, also referred to as OpenMuseBot) is fully authorized for direct use, code reuse, modification, and localization.

## External systems and data

- Do not change or rebuild New API's application, build pipeline, or images. User-requested New API configuration changes, such as model names and prices, are allowed within the requested scope.
- Other services, databases, migrations, volumes, backups, and out-of-scope files require explicit user authorization before modification or cleanup.
- Do not run global Docker prune commands. Remove only identified module images or caches with no running or stopped container references; retain the current and rollback images.

## Working tree and release

- Treat uncommitted changes as user-owned. Do not reset or overwrite unrelated work. An authorized release includes current changes to the three product modules; do not require status, diff, preflight, or upstream checks unless requested.
- Deploy through `wangh/deploy/production/compose.json`. Update that canonical file before deployment; cache Compose files are evidence only. For an app-only release, if Compose proposes recreating unrelated services such as Redis or PostgreSQL, stop and correct the invocation.

## Development standard

- Follow [DEVELOPMENT.md](DEVELOPMENT.md) for implementation, user-facing copy, and regressions from production incidents. Record new incidents there instead of duplicating rules.
