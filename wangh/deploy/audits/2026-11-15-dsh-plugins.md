# DSH plugin backports — 2026-11-15

DSH remains based on `0.2.2-rc.1`. Selected upstream plugin changes are ported
into the existing OpenWebUI–DSH–Terminal integration, with no Session-format or
production database migration.

Activated with release `0.9.1-20261115-020200` on 2026-11-15 at 02:58
Asia/Shanghai. WebUI and all four DSH Workers are healthy; the native wire
version remains `rc1`.

| Plugin | Upstream references | Applied behavior |
| --- | --- | --- |
| Compaction | `9ebb02afb7`, `77e491f9b0` | Summaries use the last committed assistant route, preserving the selected destination model and removed-provider fallback |
| HTTP fetch | `02e5c89fdd`, `38921fcac5`, `2e65fefdd9`, `c20a2bee3a` | Bounded typed transport failures, internal original causes and existing localized tool-row summaries |
| Web arguments | `6b87d9ce22`, `4f62401683` | Empty or malformed tool arguments use `INVALID_ARGS` consistently |
| Skills | `514ceb0438`, `4f62401683`, prerequisite `5393d6d05b`, `8ba7b65db3` | Distinguish unavailable/non-invocable skills, invalid definitions, read and workspace-payload preparation failures |
| Subagents | `d2d79aae65`, prerequisite `aa90f0be56`, `3f3e9caeae` | Structured route, provider, context, continuation, persistence and ownership errors |

The minimal shared prerequisite is `ToolContextUnavailableError` on the existing
core/tools export surface. Error classes retain the existing local
`HarnessError` identity; the new upstream error package is not introduced.
Stored tool errors remain string metadata and historical codes remain readable.
Scoped skills, office skills, research routing and current Chat/Work behavior
are preserved. Search/fetch remain distinct backend tools and billing records;
the unified Chat switch, Work forced-on behavior and professional search do not
change. Hosted gateway transport behavior remains separate from HTTP fetch.

Focused evidence:

- Compaction: 215 tests passed across six files, including actual Loop/Loader
  composition, native Responses, model switching, manual compaction, checkpoints
  and cancellation.
- Web: 235 tests passed, plus 119 hosted-tool/credentialed-egress/service tests.
- Existing frontend web tool row: 25 tests passed, covering all seven classified
  causes, details expansion and legacy error fallback.
- Skills: 204 tests passed across seven files, including historical errors and
  bundled office skill loading.
- Subagents: 502 tests passed across 19 files. A seeded child now records its
  resolved model selection before its first turn, so inherited parent request
  headers cannot override an explicit child route or reasoning effort. The
  regression covers parent-route inheritance, cold resume and the real Loader
  composition. Ordinary AgentModel precedence and Session formats are unchanged.
  The final same-route image-option preservation refinement passed all 209
  affected continuation, fork, inheritance, child and composition tests.
- The new synthetic HTTP transport-failure snapshot passed both refresh and
  read-only replay without an inference provider.

The global snapshot corpus is not claimed clean. Only the new synthetic fetch
scenario is used for focused recorded-session verification; it does not inspect
user histories or contact an inference provider.

## Context and sidebar changes prepared later on November 15

These changes were subsequently deployed in `0.9.1-20261115-070228`.
OpenWebUI, the complete DSH runtime closure and the Executor were rebuilt.
WebUI and all four Workers are healthy; new Executors use this release and
existing Executors follow normal idle replacement. PostgreSQL and Redis kept
their container identities and start times. The release retains 2,541 earlier
DSH browser-resource URLs. No production database migration or New API build
was performed.

- Updated the `dsh-context` reference checkout to `c1c129a` (package `0.84.1`).
  Its latest change repairs Fleet rosters on rc.2; the plugin is not mounted in
  our rc.1 product. Native context occupancy already uses the same
  `projectedTokens ?? pressureTokens` projection. The compact display now keeps
  one decimal place and hides invalid token counts or capacities.
- Adapted Insights input/output totals and cache-hit rate to the existing
  subscription cards, daily selection and model distribution. All totals come
  from the current user's settled receipts; missing historical cache reports
  remain unavailable. Current context estimates never determine billed usage.
- Compared `DSH-better-sidebar` `2811573c` (`0.32.1`) and ported authored
  `file:` and `data:image/*` Markdown image support into the existing preview.
  Local images retain the authenticated file route and workspace permissions.
  Current-file highlighting and reveal already exist locally.
- File search and compact directory chains remain useful follow-ups. They need
  scoped Host search/tree operations; the plugin editor, Git gutter and diff
  interfaces require separate adaptation. The Markdown TOC was adapted in the
  subsequent change below. The rc.2-only menu and Agent Team changes are not
  applicable to the current host.
- The attachment drop invitation now follows the visible conversation pane
  rather than the viewport; dragging over the workspace keeps its own target.

Focused verification: 23 subscription backend tests, 27 subscription frontend
tests, 71 context/token-meter tests, 52 Markdown preview tests and 24 attachment
tests passed. No user conversation contents or paid model calls were used.

## Additional sidebar and subscription insights

Deployed in `0.9.1-20261115-072033`, using the same reference checkouts and
preserving the rc.1 host and existing OpenWebUI settings design. WebUI and all
four Workers are healthy; the rebuilt Executor is configured for new workspaces.
Eleven older workspaces had 88 non-service processes at release time;
they were preserved pending investigation of their idle lifecycle. Inspection
subsequently identified 30 idle interactive shells and 58 sandbox wrappers,
not 88 executing jobs. PostgreSQL
and Redis kept their identities and start times. No database migration ran.

- The selected-files toolbar now puts Download between Reference and Trash.
  A single file uses the existing original-byte download; multiple entries or
  a directory use one ZIP through the existing Terminal archive builder. The
  BFF resolves every entry against the owned conversation's workspace before
  forwarding it. Nested selections are deduplicated, visible names replace
  internal paths, and errors retain the selection for retry.
- The file tree adds expand-next-level, collapse-all, and a stored hidden-file
  preference. Expansion uses existing tree subscriptions rather than a
  recursive workspace scan; collapse releases child subscriptions.
- Markdown previews add a compact heading menu using existing primitives and
  rendered headings. It reads only the loaded document when opened, preserves
  preview space, and supports keyboard navigation and chapter scrolling.
- Subscription trends and model distribution share cost, token and request
  selectors. Each metric is ranked before the remaining models are folded
  into Other. Token composition and settled tool requests/costs follow the
  selected cycle or day. The existing summary space shows active days and
  average tokens per model request, excluding tool and image receipts.
  Missing historical cache reporting remains unavailable; no conversation
  content or DSH log scan is used.

Focused verification: 26 subscription backend tests, 29 subscription frontend
tests, 23 Markdown preview tests, 112 file-sidebar tests, 32 Terminal download
and archive tests, three archive BFF tests, and package type checks passed.
The ZIP browser handoff buffers the completed archive as a Blob; individual
files retain the existing browser download. Existing Executors need the new
archive endpoint before ZIP downloads are available; an older Executor returns
the localized workspace-update message instead of accepting an unscoped request.
Build and deployment results are recorded with the release on SATA.
All ten DSH build gates and both image startup smokes passed. Browser artifact
validation covered 88 packages, 99 factories and nine asynchronous chunks.
Four unreferenced intermediate images from this build were removed; current
and rollback images were retained.


## Workspace idle lifecycle correction

Server patch `0.9.1-20261115-074503-idle` is deployed. It retains the existing
frontend artifacts and Worker/Executor images from `0.9.1-20261115-072033`.

- Idle interactive prompts and their sleeping sandbox wrappers no longer
  count as executing work. Commands, services and unknown process states
  remain protected. Process existence or zero CPU time alone is not used as
  the idle decision.
- Passive workspace watches use existing runtimes without provisioning or
  touching activity. Sleeping runtimes retain the displayed tree; explicit
  use resumes them and the watcher recovers. Shared-folder path projection
  is retained, and passive listing does not create missing directories.
- Actual PTY input reports activity. Resize/ack messages and passive polls
  do not. Shared heartbeat timestamps preserve elapsed idle time.
- The first automatic sweep retired all 11 previously stuck workspaces. One
  recently touched workspace remained below its 30-minute timeout. All 24
  mounted home/workspace directories still exist; no file reset was run.

Verification: 276 backend tests, 67 runtime/base lifecycle tests, and 31
resource-drift/isolation tests passed. The packaged modules load successfully.
WebUI and all four Workers are healthy; PostgreSQL and Redis are unchanged.
A read-only route lookup for an absent runtime returns 404 without creating it.
No user conversation contents or inference-provider calls were used. A lone
interactive shell waiting inside certain read builtins can resemble a prompt
in a process snapshot; ongoing model runs and real terminal input retain their
independent activity protection.

## File controls and ZIP rollout correction

The follow-up removes expand-next-level, collapse-all and the hidden-file
preference, including unused state, actions and translations. Ordinary folder
expansion, sorting and selection remain. Old retained hidden-file preferences
no longer suppress entries. The bottom toolbar still uses Reference, Download
and Trash in that order: one file downloads its original bytes; multiple files
or any folder download one ZIP.

The reported ZIP failure came from the final old Executor, which lacked
`/files/workspace/archive`. With no active conversations, jobs or executing user
processes, it was retired through the existing lifecycle endpoint without
resetting files. The configured replacement image includes the scoped archive
endpoint. No unscoped fallback was introduced.

Verification: 288 sidebar tests and its type check passed. HTTP requests against
the packaged Executor using synthetic files verified original-byte single-file
downloads, a single-folder ZIP, a mixed-selection ZIP and empty directories.
All ten DSH build gates, both runtime startup smokes and client artifact
validation passed. Release evidence: `0.9.1-20261115-080354-files` on SATA.
The release is deployed; WebUI and all four Workers are healthy. PostgreSQL
and Redis retained their container identities and start times.
