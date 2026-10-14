# Progressive workspace preparation

Release `0.8.0-20261014-162518` separates conversation opening from the first preparation of workspace content. It reuses the existing Session references, resource pins, directory face, document previews, paging and saved docking layout. No Session-format migration or model request is added.

## Loading and restoration

A committed rightbar View observes its original Session reference until the Session is open. Two animation frames then leave a paint opportunity for the conversation before workspace preparation starts. This is not a strict acknowledgement that every Chat node has painted. Retirement, unmount, failed opening and reconnect before preparation cancel the pending work; an already prepared retained View keeps its readiness and caches.

Saved width, expansion, pane sizes, selected tabs and floating windows remain available immediately. Only the first body mount waits; tab titles, selection, close controls and docking remain operable. First resource pins require a selected tab in an expanded pane or a floating window. A restored hidden tab that has never been visited starts no file metadata request or preview read.

The Files title and body share their existing store and directory face. After conversation readiness, the title can prepare the current root listing through the existing list request and BFF cache. Preparation performs no recursive scan and starts no directory watch. Opening Files adopts those entries and resumes the existing tree observation. Scope changes and cancelled occurrences reject late results.

Text previews defer their automatic first read, line continuation and refresh while hidden. Existing in-flight reads keep their original lifetime. Collapsing or changing tabs within a live View preserves cached pages and scroll. Existing `keepMounted` types retain their View when switching Sessions. When an ordinary, non-retained View finally leaves, its resource pins, watches and preview buckets are released; returning restores the saved layout and reloads the selected file. This does not create an unbounded cache of every previously opened Session.

The final-release callback leaves store adoption intact and ignores an older View if a newer View already owns the same Session. This covers a retained header reference and rapid A → B → A navigation without losing the saved inventory or cancelling the new occurrence.

## Transport

Workspace-watch path authorization now runs in its own cancellable task. A slow authorization no longer occupies the same WebSocket's receive loop ahead of conversation follow. Envelope, ownership, current path scope, duplicate stream identity and the 128-stream cap remain enforced. Cancellation and teardown suppress late watch results. No authorization cache is introduced.

## Validation and limits

The client libraries, Apps Web and WebUI build successfully. The required GUI unit lane passes 10,283 tests with one skipped across 632 files. Focused backend transport/workspace checks pass 273 tests, including blocked authorization, cancellation and fresh admission. Component regressions cover frame scheduling, failed-opening recovery, split/floating visibility, hidden reads, shared root preparation and final View release.

The actual-image Files/text fixture passes 19 recorded assertions. It covers restored expanded split layout and selected preview, no first read/stat/targeted watch for an unvisited hidden tab, same-View collapse/reopen and tab-switch scroll retention, final non-retained View watch cancellation, and return with saved geometry and a fresh selected-file read. The iframe element, document and source remain resident; no page error, console error or model prompt occurs. The initial cached runner stopped because it waited for the retained body before the asynchronous expansion state committed; its corrected wait and complete rerun are preserved alongside the first report. Product source did not change for that correction.

On the first synthetic history click, the native snapshot arrives at 111.2 ms, the conversation marker is visible in the DOM at 190.1 ms, workspace readiness is observed at 224.2 ms and the first workspace request starts at 224.4 ms. These instrumented DOM/wire observations establish ordering for the fixture, not compositor paint or a production speed benchmark. See `actual-image-progressive/BROWSER-EVIDENCE.md` and `actual-image-progressive/browser-results-rerun1/report.json` in the release directory.

The four assembled sidebar/details suites initially record 22 passed and two failed. One test expects an obsolete welcome heading; the other presses an offscreen tab behind a strip control after resizing. Only the test expectations and pointer targeting are corrected. The official details suite then passes its one test, and the official pointer case passes with its other 14 cases filtered out. Gesture assertions and product rendering remain intact. Initial failure evidence remains in `built-sidebar-results.json`; final evidence is in `built-details-final-results.json` and `built-pointer-final-results.json`. The prior broad browser lane still retains unresolved failures and is not a full browser pass for this release.

This change does not defer the whole initial Client plugin graph and does not establish that all reported production waits of 2–5 seconds have been eliminated. Claude/Kiro image usage, billing and compression thresholds are unchanged. Production deployment evidence is recorded separately in the release directory.

## Deployment

Activated `0.8.0-20261014-162518` on 2026-10-14 at 17:14 Asia/Shanghai. WebUI and four Workers are healthy; the local and public `/api/version` endpoints both identify this release. Persistent mounts and memory limits match the pre-deployment snapshot. All seven active production Executors keep their container ids, image ids and start times. Live verification matches 5,394 WebUI files and 1,493 explicitly tracked runtime files in each Worker. Before activation, the complete packaged Worker verification covered 28,905 files and the retained Executor verification covered 500 files.

The initial startup-log review records no error, warning, timeout or slow-loading indicator in the five service logs, and no OOM-killed service. This short startup window does not establish latency under production traffic. Compose reports its existing `mineru-api` orphan warning; that unrelated service is retained. The isolated actual-image fixture is removed with its scoped teardown, and its reports and private state remain available for review.

Deployment evidence: `production-verification.json`, `production-file-verification.json`, `production-worker-file-verification.json`, `production-executor-preservation.json`, `startup-log-review.json` and `deploy.log` in the release directory. Only the WebUI and Worker image references change in the tracked production compose file.

Private evidence: `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261014-162518` and `/home/wanglab/.cache/wanglabai/investigations/20261013-click-mobile-claude`. Fixtures use isolated synthetic conversations and files; no production dialogue, upload or credential appears in this audit.
