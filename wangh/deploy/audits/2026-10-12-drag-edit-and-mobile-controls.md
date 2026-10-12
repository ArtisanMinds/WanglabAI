# Drag cleanup, source editing and mobile controls

Deployed 2026-10-12 at 21:07 Asia/Shanghai. Public and local build identity is
`0.8.0-20261012-195809`; WebUI image is `wanglabai:0.8.0-20261012-195809-r2`
and all four workers use `wanglabai-dsh-worker:0.8.0-20261012-195809`.
The parent source commit was `53b6ced7ebe3c23a64eda2cfe36a07e5d884e55b`.

## Behavior and reuse

- A file upload region can consume `drop` before the document attachment
  listener runs. This left the drag invitation active, including after a later
  successful cross-iframe folder upload. The native document listeners now
  reset drag state in capture phase and on document exit/cancellation. Upload
  intake stays with its existing owner. Idle pointer input returns without a
  state update; no host bridge, synthetic event or loading request was added.
- The native preview's existing viewer menu now offers Source code for plain
  text and suffixless text as well as Markdown. It reuses CodeBlock editing;
  binary viewers retain their registered behavior. No separate Source button
  or duplicate editor was introduced. Editing is available after full text EOF.
- WorkspaceStorage supplies a scoped writer to the existing FileItemModal and
  LazyCodeEditor only for live physical workspace files. Save and Cancel reuse
  the Source page; failed saves retain the editable draft. Changing scope or
  preview aborts pending saves and stale completions cannot replace a new view.
  Attachments, trash and legacy aliases remain read-only.
- Host and native writes validate authenticated scope, relative path, existing
  regular UTF-8 content and the existing 50 MiB limit before using Executor
  `files/write`. Project storage observations update after a successful save.
  The paged reader preserves terminal empty lines; unchanged bytes, BOM,
  uniform CRLF and final blank lines are retained. No preview pre-read was added.
- The shared CodeEditor passes its loaded highlighter through the maintained
  plugin's Promise API. This avoids synchronous dispatch during CodeMirror
  reconfiguration, without changing editor/highlighter implementations.
- Mobile uses the existing conversation-list button on the left and workspace
  button on the right. Existing IconButton/sidebar colors, 32px bounds, 20px
  icons and 8px corners remain shared. The existing iframe ResizeObserver
  measures both edges; native tabs and fullscreen controls use those insets.
  The 320px layout retains all entrances without iframe reload or RPC.
- After a WebUI restart, a retry previously rebound a retained active native
  turn and called `session.setTools`, which rejects active work and loses the
  image executor on rebind. Only retries now inspect existing history first.
  An unchanged native epoch and this prompt's exact source RPC identity are
  both required to retain the binding, refresh run-owned credentials and
  consume existing work. Fresh requests keep their prior setup and RPC count.

## Verification

- Native attachment component lane: 16 passed; trusted Chromium file drags:
  9 passed, with a sequential pre-fix reproduction retained.
- Native document preview component lane: 99 passed and package type check
  passed. Broad native GUI unit run: 10,214 passed, one skipped, one failed
  due to the viewer-title expectation. That test expectation was corrected;
  the registration lane then passed all five cases. The full suite was not
  rerun after this correction.
- Host file-edit/API/locale lane: 20 passed; final shared-editor/UI lane:
  18 passed. Global Svelte check reports 318 errors and eight warnings, with
  no errors in modified product components or the new modal test.
- Backend workspace/native resource lane: 169 passed; retained active work,
  streaming and dispatch lane: 118 passed. Tests used isolated network-none
  containers, read-only source and private temporary database fixtures.
- Real compiled WorkspaceStorage, FileItemModal and CodeMirror browser:
  four scenarios passed, including save, cancel, failed-save draft retention,
  theme changes, repeated mounts and disposal. No page or plugin errors after
  the highlighter fix; the intentional HTTP 403 is recorded. The minimal
  fixture styles verify interactions rather than full production appearance.
- Compiled real mobile header/native dock browser: six scenarios passed across
  320/390/1440px, light and dark. Independent controls, tab non-overlap,
  terminal/folder entrances, fullscreen return and stable iframe were checked.
- Both production builds and final offline DSH overlay replay passed. Worker
  packaging replaces only four client bundles, preserves the package roster,
  all bootstrap modules and symlinks, and retains the Terminal package.
- Isolated image checks: 5,005 WebUI and 28,386 Worker hashes, no mismatches.
  After activation: all five services healthy, exact public/local identity,
  preserved mount sources and memory limits, WebUI hashes and four changed
  bundle hashes on each worker match. Executor and database containers retained.

The full assembled built-browser replay recorded failures in document preview,
schedule, plugin manager, chat rail, seeded history, settings and child-call
scenarios. It was interrupted after these failures. The failures and exit 130
are retained in `gui-web-replay.log` and `gui-web-status.json`; no baseline proof
establishes that they are preexisting. This release is focused verification of
the changed surfaces, not complete GUI acceptance.

## Limits and startup observations

The original-file check and write are separate operations, without atomic
compare-and-swap. Concurrent replacement or editing is not conflict-safe.
Edited mixed newline files can normalize under the existing browser editor;
unchanged mixed newline content is retained.

The first startup log sample has no traceback, SQLite lock, native active-work
rejection, module-loading failure or OOM. It includes eight internal `/health`
503 responses during startup and 22 scoped workspace PNG reads returning 404.
These statuses are recorded separately and are not treated as successful GUI
verification or attributed to this change without additional evidence.

No data migration, user-file cleanup or model request was performed by the
checks. Conversations, uploads, original files, persistent mounts, formal
backups and Executor were preserved. `VERSION_NOTES.md` is unchanged.

## Evidence

- Release directory:
  `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261012-195809`
- Drag browser:
  `/home/wanglab/.cache/wanglabai/investigations/20261012-drag-overlay-browser`
- Source editor browser:
  `/home/wanglab/.cache/wanglabai/investigations/workspace-edit-browser`
- Source editor/backend:
  `/home/wanglab/.cache/wanglabai/investigations/startup-20261011-173608/workspace-source-edit-20261012.md`
- Retained native recovery:
  `/home/wanglab/.cache/wanglabai/investigations/startup-20261011-173608/active-native-recovery.md`
- Mobile controls:
  `/home/wanglab/.cache/wanglabai/investigations/20261012-mobile-workspace-controls`
