# Agent Note: Selective upstream stability and file tools

Status: implemented

English | [中文](2026-09-19-selective-upstream-integration.zh.md)

## Problem

The local upstream checkouts contain useful stream, process, cache, and file-review improvements, but their complete applications do not match WangH's session format, user authorization, frontend composition, or New API settlement. A wholesale DSH update would couple these improvements to a session-format migration. Independent preview and review interfaces would also duplicate existing renderers and authentication rules.

## Decision

WangH retains session format 0 and integrates bounded changes at their existing owners. The [PI dependency patch](../../../../patches/README.md) keeps the pinned catalogue and dependencies while correcting buffered event delivery, provider overflow classification, Gemini thinking capabilities, and Claude model-alias replay. Streamed tool arguments accumulate as raw deltas and are parsed at completion, avoiding repeated parsing of an increasing prefix. No dependency model catalogue replaces the administrator's visible models.

The [conversation UI](../../../../packages/client/ui-conversation/README.md) pauses hidden-page display clocks and extends its existing context panel from already-published projections. The [host Office cache](../../../../../../src/lib/utils/officePreviewCache.ts) reuses converters with content-version keys and bounded retention. Neither path adds a renderer, model call, or billing estimator. New API receipts remain authoritative for charges.

The existing file-change action opens one shared modal for loaded tool edits, manual saves, and optional comparison of two authorized workspace files. The [OpenTerminal implementation](../../../../../open-terminal/README.md) extracts text in a cancellable child process. WangH checks ownership and workspace paths before contacting an executor; the executor checks resolved paths again. Direct and policy proxy routes propagate cancellation while waiting for response headers. Comparison performs no file writes and is unavailable in administrator inspection.

[Redis cleanup](../../../../../../backend/open_webui/socket/utils.py) uses owner-checked lock operations, bounded hash scans, and atomic expiration that rechecks current heartbeats. Cleanup retries after contention or transient failures. OpenTerminal background processes and PTYs retain user/session owners; HTTP and WebSocket forwarding preserve the same session identity. These changes supplement the [permission lifecycle decision](../bug-fix/2026-09-13-conversation-permission-switch.md).

[Draw.io and Excalidraw](../../../../../runtime/bundled-skills/README.md) are optional market workflows with explicit user invocation. They deliver editable native files and workspace SVG previews using installed tools. They do not start an editor server or add frontend dependencies. The [embedded controls decision](2026-08-21-wangh-embedded-conversation-controls.md) and [context projection decision](../bug-fix/2026-08-05-context-meter-blind-to-compaction.md) continue to govern their respective mechanisms.

The [compaction backend](../../../../packages/compaction/compaction-basic/README.md) keeps the current model and administrator thresholds. GPT Responses routes use canonical native windows when the upstream supports them; an explicit unsupported response permits a same-model text checkpoint. Pi file-operation tracking and bounded summary instructions supplement the existing tool-pair transaction. Lower supported summary effort and a capacity-bounded 16,384-token default reserve output space for the checkpoint. Original events remain available for model changes, forks and history views. Usage reads the turn's stored reasoning or image settings, never today's selected settings.

## Alternatives considered

**Replace the local DSH tree.** Upstream's session format 3 and changed composition require a separate migration; stream and preview improvements do not justify that dependency.

**Compare documents in the browser or the request event loop.** Extraction and worst-case diff work can block interaction or other requests. A bounded child process permits reliable cancellation and leaves existing preview renderers reusable.

**Add file rewind and an Office editor in the same integration.** Rewind needs explicit treatment of shared branches, attachments, and billed history. Univer introduces another editor and resource lifecycle. Both remain deferred rather than exposing incomplete editing semantics.

**Inherit high conversation thinking for summaries.** Compaction transfers state rather than solving the task. High thinking can exhaust the summary allowance; a lower supported level reserves room for the checkpoint. Native encrypted state stays route-specific rather than being flattened to text or sent to another provider.

## Consequences

Comparison describes extracted content, not visual equivalence, and never restores files. The change viewer covers loaded history plus bounded browser-local manual-save records; it is not a complete audit log. Context diagnostics are estimates and are separate from charges. Diagram previews are identified as schematic when a native exporter is absent. Existing icons, semantic color tokens, and translucent surfaces remain the UI's styling source.

## Testing

Focused keyless checks cover native compaction continuation and repeated compaction, checkpoint persistence and model changes, unsupported fallback, output budgets, file records, historical usage settings, image title fallback, authorization, and New API attribution. The assembled headless compaction replay covers overflow recovery and refusal protection. Runtime packaging and isolated startup verify the shared release identity. Actual native support remains specific to the upstream route; an unsupported production GPT channel does not establish native continuity.
