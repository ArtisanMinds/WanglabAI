# Startup errors and workspace tooltips

Release: `0.8.0-20261011-175119`, based on `0.8.0-20261011-045232`.
Deployed at 2026-10-11 18:01:04 Asia/Shanghai. All five services are healthy,
public/local release identities match and persistent mounts are unchanged.
Production confirms WAL with the existing 5,000 ms busy timeout. A consistent
98,304-byte Terminal configuration backup was verified before activation.
This change does not migrate conversations, uploads, workspaces or sessions.

## Workspace controls

The screenshot shows the fullscreen button while hovered. Actual painted hover
bounds for fullscreen, terminal and the host sidebar controls are all 32 × 32
pixels on desktop and mobile. Seven measured hover cases retain identical
before/after pixels. The existing 20px icons, 8px corners and accessibility
focus styling are retained.

Embedded fullscreen, split and close tooltips omit shortcut badges. The
registered commands and `aria-keyshortcuts` remain; Ctrl+Alt+Enter still enters
and leaves fullscreen without reloading the conversation. Standalone tooltip
behavior is unchanged. No additional CSS or button component is introduced.

## Startup-window findings

The common cutoff is 2026-10-11 17:37:50 Asia/Shanghai. WebUI started at
05:22:56; the four Workers started approximately six seconds earlier. This is
about twelve hours of startup-window evidence, not a 24-hour audit.

| Finding | Observed scope | Assessment |
| --- | --- | --- |
| Three SQLite lock incidents | 14:05:09 and 16:33:22 idle reaper failures; 16:04:32 `/api/v1/agent-runtime/route` HTTP 500 | Terminal lifecycle reads failed in `reset_due_for`; six traceback sections represent three incidents. The lock holder is not identified. |
| Fifteen public HTTP 502 responses | All at 05:22:58–05:23:04 | Nginx reported connection resets immediately after startup; none were recorded later in this window. |
| Eleven public HTTP 499 responses | Native list/catalog/command/create requests | The caller disconnected; these records alone do not distinguish navigation, cancellation, network failure or slow service. |
| Four send-after-close warnings | Recorded lifetimes 100–110 ms | These are closed-stream diagnostics, not normal navigation timing. No new handshake timeout was recorded. |
| Two internal executor HTTP 409 responses | Both at 15:03:50 | Capability conflicts; response details and affected turn outcomes were not logged. Ownership guards remain intact. |
| One internal file-list HTTP 404 | 12:37:10 | Terminal-policy file enumeration; the failed path/policy and user-visible outcome are not established. |
| One local lease-lost warning | 14:09:27 | The dispatcher cancelled its local task after losing the lease. The final user-visible outcome is not established. |

The exact WebUI HTTP parser found one HTTP 500, not the inflated count from
matching status-like numbers anywhere in log text. Recorded document, new
session, history import, workspace and catalog responses were HTTP 200; this
does not establish that every browser completed rendering.

All five containers had zero restarts, zero OOM kills and zero cgroup memory
failures. WebUI peaked at about 1.94 GiB. Individual Workers peaked at
0.32–0.44 GiB, below their retained 16 GiB limits (64 GiB total).

Native records in this window contain three turns: two completed and one
aborted following a compaction cancellation. Two local read-tool errors
(`FS_SANDBOX_DENIED` and `FS_NOT_FOUND`) occurred in a turn that later
completed. No missing-argument, bare stream-read-error or model-retry marker
was found in the decoded window or corresponding backend log. This small
window cannot establish that all model and recovery paths work.

## Terminal database repair

File-backed SQLite connections now enable WAL so lifecycle reads can proceed
while a writer holds a transaction. Initialization races share the existing
driver lock budget (five seconds in production), restore that budget and close
failed unpooled connections. PostgreSQL and in-memory SQLite retain their
existing behavior. Writes remain serialized by SQLite.

A real rollback-journal file reproduced the production SELECT lock error.
WAL permits the same lifecycle, provision and reaper reads during the held
write transaction. Production-matching SQLAlchemy 2.0.48 and aiosqlite 0.22.1
passed eleven focused cases with warnings treated as errors, including
concurrent initialization, bounded failure, cancellation and connection reuse.

Only the installed `terminals/db/session.py` is replaced in this release's
WebUI image. Its original bytes matched the repository's prior revision.
Other installed Terminal files, including the customized runtime router, are
retained. The release-specific build recipe and package hashes document this
narrow overlay; the regular Dockerfile retains its full source installation.

## Timing limits and validation

Current Nginx and WebUI access logs have no request-duration field. They cannot
provide page-click, new-conversation or history-open latency percentiles, or
separate browser initialization from server/network time. No page-performance
change is inferred from these logs.

The shared New API relay recorded 113 valid streamed first-SSE timings:
median 6.420 seconds and p95 26.517 seconds. Its `frt` is milliseconds and marks
the first accepted SSE data, not necessarily visible text. Five nonstreaming
`-1000` sentinel values were excluded. This shared relay sample is not a
per-user or page-loading measurement.

Sidebar type checking, bundling and 41 existing focus cases passed. The
isolated browser verified removal of all three shortcut badges, retained
keyboard behavior, unchanged hover geometry and no browser errors. Fixture
containers, networks and credentials were removed. No paid model request or
full GUI suite was run for this focused change. Both release builds, offline
DSH/Terminal overlay replay, 28,386 Worker and 4,961 WebUI packaged-file hashes
passed. The complete client roster remains 84 exports and 73 dynamic factories.

Evidence:

- `/home/wanglab/.cache/wanglabai/investigations/startup-20261011-173608`
- `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261011-175119`

Raw logs remain private; tracked reporting contains aggregate metadata only.
