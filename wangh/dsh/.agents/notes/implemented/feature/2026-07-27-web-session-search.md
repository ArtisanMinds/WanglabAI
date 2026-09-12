# Agent Note: Web past-session search

Status: implemented

English | [中文](2026-07-27-web-session-search.zh.md)

## Problem

The Web sidebar exposes session titles and Workspace membership but cannot retrieve a past conversation from words that appear only inside its messages. Scanning histories in the browser would require attaching or loading every session, duplicate the existing indexed-search service, and make cold persisted sessions both slow and easy to omit. The product also needs a predictable failure path: an unavailable derived index must not erase title matches that the client can compute locally.

## Decision

The shared Web/headless composition mounts [`@deepseek-ai/dsh-session-query-sqlite`](../../../../packages/session-query/session-query-sqlite/README.md) with `openAt: first-search` and an in-memory database. The service is ACTIVE at boot, while its `node:sqlite` module and connection-private handle open only on the first content query. This keeps Node 22 startup output free of SQLite's experimental warning before search is used without promising to suppress the warning when search first imports the module. Each service instance owns its index, preserving the SQLite backend's single-owner contract across parallel CLI or Web invocations without leaving process-scoped derived files behind. The database starts empty and lazily reconciles live and persisted sessions on that first query. It remains a disposable derived index, separate from canonical JSONL persistence.

The host gateway exposes `session.search` through the existing typed RPC stack. It derives authorization from the same visible summaries as `session.list` and passes those ids to `ctx.sessionQuery.searchSessions`, requesting ranked current-surface `user/message` and `assistant/message` matches. SQLite applies the session selection within both source queries, using one JSON binding per id list. Unrelated sessions cannot displace authorized matches or consume pagination work. Every returned hit's session id, best-match session id, surface, and event type are revalidated. Snippets contain at most 240 Unicode code points, enforced by the Host and wire schema.

The Host consumes pages until it has 20 authorized sessions plus one lookahead or exhausts the stream. Pages start at 20 hits; a first-page `SESSION_QUERY_INVALID_LIMIT` halves the size through 10, 5, 2, and 1, retaining that size across continuations and stale-generation restarts. A stale continuation discards partial results and restarts against the original visibility snapshot. Limit probes and stale retries share a 100-call budget; oversized pages, repeated cursors, or an unexhausted stream at that limit return an `internal` error. The carrier signal cancels source listing and provider calls and takes precedence over concurrent failures. Missing services and unrecovered indexing failures do not mutate canonical session storage. The response remains one bounded page; `hasMore` asks the UI to narrow the query.

[`WorkspaceBrowser`](../../../../packages/client/ui-workspace/README.md) keeps metadata and content search deliberately separate. Its default copy is English, and its input plus defensive request path remove NUL and cap queries at the request schema's 500 UTF-16 code units without splitting a surrogate pair. A non-blank query immediately computes case-insensitive title and Workspace substring matches from the Session list, starts a 250 ms debounced content request, aborts the preceding request when the query changes, and ignores stale completions. It merges local matches first in recency order with backend-ranked content-only matches, deduplicates by session id, and renders a flat list regardless of the normal grouping mode. Each row shows the title, Workspace, and an available one-line snippet. Selecting a row opens the Session only and preserves the query; it does not navigate to an exact event.

The result bound is one protocol constant, not per-connection state. `SESSION_SEARCH_RESULT_LIMIT` lives beside the response schema that enforces it in `dsh-host-apiproxy`, and `SessionRuntime.searchResultLimit` re-exposes that constant for presentation plugins. Reaching it from a feature is an explicit widening of the sessions domain: `ISessions` — the face injected as `ctx.sessions`, and therefore what the test runtime's sessions double must implement — declares the search verb next to that bound. The connection handle does not carry it: a per-connection field would imply a transport-varying or server-negotiated bound that the schema's fixed `max` forbids, and would leave the same fact with two homes in the same module.

Content matching retains SQLite FTS5 token/phrase semantics for queries without Han characters. Queries containing Han characters use literal, case-sensitive substring matching on existing stored text: `搜索` matches `会话搜索功能`. This query-only change does not migrate or rebuild indexes. Operators remain inert data and no fuzzy or prefix expansion is introduced. The shared semantic projection excludes reasoning blocks, so UI search never returns private reasoning. Title and Workspace matching remains client-side substring matching.

## Failure and visibility contract

Embedding gateways may supply `sessionIds` to intersect the list-visible set with authenticated conversation ownership before accepting results. WangH sends only each user's current bound session ids to their assigned Workers, so a replaced edit history and another user's conversation cannot displace authorized matches in the bounded result. Search remains a derived read of DSH history; the OpenWebUI chat JSON does not receive a second transcript.

Search never widens session visibility: cold sessions without a servable cwd are absent for the same reason they are absent from `session.list`, and only provider hits whose ids occur in that baseline can leave the Host. Shadowed and log-only events, tool events outside message content, errors, todos, and other trace records do not produce UI hits.

While the first or a later content request is pending, the UI keeps immediate metadata matches and shows a history-search status. If the backend fails, the same rows remain and a warning explains that content search is unavailable. Zero merged rows produce an explicit empty state. More than 20 candidate rows produce a refine-query hint.

## Alternatives considered

- **Scan every session history in the browser** — rejected because it attaches transport and fold cost to the UI, misses cold logs unless they are loaded, and duplicates the semantic extraction and source reconciliation already owned by `ctx.sessionQuery`.
- **Make trigram or fuzzy search part of the first release** — rejected because it changes index size, ranking, short-query behavior, and product expectations. Trigrams also do not by themselves solve two-character queries. The first release uses the existing backend contract and leaves recall expansion as a separate measured decision.
- **Return event addresses and jump to the exact match** — rejected for this release because conversation virtualization and stable event navigation need a separate UI contract. Session-level navigation is useful without coupling search to that work.
- **Expose cursor pagination in the sidebar** — rejected in favor of a fixed top-20 surface and a narrow-query hint; this keeps the interaction and cancellation state bounded.

## Consequences

Past persisted conversations become discoverable without opening them first, while the host retains one visibility boundary and one semantic-index implementation. Immediate local results hide most request latency, cancellation prevents obsolete queries from repainting the list, and backend failure degrades to the behavior available before content search.

The first content query can take longer because it imports and opens SQLite before paying lazy reconciliation. Han-character queries scan stored text within the requested session selection; other queries retain FTS5 token/phrase recall. Results are session-level, capped at 20, and have no paging or exact-message navigation. A repeatedly stale provider attempt that does not complete within 100 calls takes the metadata-only failure path.

## Testing

RC38 checks cover Chinese substrings in live and persisted bodies, match-centered snippets, scoped ranking and pagination, unchanged English phrase behavior, and 125,000-id selections without per-id SQLite bindings.

Host tests pin request and response validation, visible-session filtering, event/surface filters, result and snippet bounds, adaptive provider limits inside the shared call budget, learned-limit stale restarts, cursor and cross-page deduplication behavior, cancellation precedence, and failure mapping. SQLite lifecycle tests pin eager activation, first-search opening and failure, shared readiness, and unopened disposal; semantic extraction and SQLite/fixture search tests pin exclusion of reasoning-only text. The Node 22 compatibility gate builds the CLI and Web artifacts, boots the shipped `dsh web`/`AppCLIEntry` composition under plain Node with ambient warning suppression removed and an isolated temporary home/provider environment, waits for settled startup, and disposes it through the shipped signal path. Fixture, runtime, and UI tests pin match-centered bounded snippets, stateless delegation, the 500-code-unit query boundary, debounce/abort/stale-response behavior, local fallback, merge order, deduplication, English copy, ARIA tree membership, row rendering, and navigation semantics. A keyless assembled Web test preserves the lazy-open config while seeding an unopened persisted conversation, finds it by visible message content through the SQLite index, captures the sidebar result, opens it, and verifies that the query remains.
