# Project rules

## Scope and reuse

- Before changing anything, the main agent and every subagent must inspect how the relevant competitor or upstream product implements the same user action. Start with its source in `subproject/`. Trace the actual entry point through the implementation and compare it with the current local behavior. This applies to features, fixes, UI, copy, names, skills, configuration, documentation and refactors.
- Reuse the working implementation first. Call it directly if it is already available locally. When porting from a competitor or upstream, copy the relevant code directly and adapt only the parts required by the task. Preserve its interaction flow and use the project's established components, APIs, labels and naming functions. A similar-looking screenshot or README alone does not establish how the feature works.
- Write original code only when the user explicitly requests an original implementation or when the relevant competitor, `subproject/` and local implementations have been checked and no reusable code covers the requirement. In the latter case, identify the source paths inspected and the specific missing behavior, then implement only that gap. A general request to add, fix or optimize a feature is not a request to build it from scratch. New names or naming conventions still require explicit user authorization.
- Product code covers OpenWebUI (`src/`, `backend/`, `agent-runtime/`), DSH (`wangh/dsh/` and its overlays), and Terminal (`wangh/terminals/`, `wangh/open-terminal/`, and related runtime overlays).
- Change root build files and `wangh/deploy/production/` only when needed to build or deploy these modules; preserve their integration.
- `subproject/` is authorized as a source for direct copying and local adaptation. Preserve applicable license and attribution notices.
- OpenMausBot (`subproject/OpenMausBot/`, also referred to as OpenMuseBot) is fully authorized for direct use, code reuse, modification, and localization.

## External systems and data

- Do not change or rebuild New API's application, build pipeline, or images. User-requested New API configuration changes, such as model names and prices, are allowed within the requested scope.
- Other services, databases, migrations, volumes, backups, and out-of-scope files require explicit user authorization before modification or cleanup.
- Do not run global Docker prune commands. Remove only identified module images or caches with no running or stopped container references; retain the current and rollback images.

## Working tree and release

- Major releases must be built from the current source tree in dependency order, starting with product runtimes and build dependencies, then the application, workers, and frontend assets. Hotfix overlays, retagged previous product images, and old frozen product snapshots are prohibited for major releases. Build independent modules in parallel, verify the candidate through the normal user entry points, and deploy the complete release through the canonical Compose file. After production verification, remove identified obsolete product build artifacts, caches, and unreferenced images under the cleanup rules above, and report the space actually reclaimed.
- Treat uncommitted changes as user-owned. Do not reset or overwrite unrelated work. An authorized release includes current changes to the three product modules; do not require status, diff, preflight, or upstream checks unless requested.
- Deploy through `wangh/deploy/production/compose.json`. Update that canonical file before deployment; cache Compose files are evidence only. For an app-only release, if Compose proposes recreating unrelated services such as Redis or PostgreSQL, stop and correct the invocation.

## Development standard

- Follow [DEVELOPMENT.md](DEVELOPMENT.md) for implementation, user-facing copy, and regressions from production incidents. Record new incidents there instead of duplicating rules.
