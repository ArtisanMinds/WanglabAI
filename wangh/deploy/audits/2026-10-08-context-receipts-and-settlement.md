# Context projections, New API receipts and settlement visibility

This follow-up retains the loading/binding repair from
`0.8.0-20261008-013113`. Release `0.8.0-20261008-023643` updates WebUI and all four
Workers with unchanged volumes and the same Executor. Evidence is in
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-023643`.
`VERSION_NOTES.md`, prices, quota settlement and user conversation data are not
changed by these fixes.

## Context and receipt ownership

The local ContextMeter and `subproject/plugin/dsh-context` both consume the
native `contextPressure`, `contextBreakdown` and `tokenUsage` projections.
Occupancy prefers provider-anchored `projectedTokens`; capacity comes from the
latest request/context route. Composition is heuristic. Per-request trends are
not accumulated billing usage. No second Context estimator or dashboard was
installed to duplicate these owners.

The existing New API receipt normalizer distinguishes inclusive OpenAI input
from Anthropic uncached input plus cache read/write. The display total consists
of four disjoint buckets: uncached input, cache read, cache write and output.
Reported reasoning is a subset of inclusive output and is not added again to
input, output or the display total. Explicit provider totals are preserved in
the normalized receipt; they are not synthesized to settle a charge.

Previously the normalizer synthesized zero for absent reasoning, receipt
aggregation dropped reported reasoning, and the per-turn panel guessed native
reasoning when its output count happened to match. The existing normalization,
aggregation, shared receipt type, parser and panels now preserve complete
reported reasoning and omit it when unknown. Receipt refreshes reuse unaffected
turn values; a newly available reasoning value invalidates its own old value.
Raw Gemini candidates exclude thoughts, so only that raw fallback adds reported
thoughts to inclusive output. An already inclusive completion/output count is
never increased a second time. The existing reasoning text and styles are reused.

The plugin's old-data fallbacks differ: it can derive an anchor when projected
usage is absent and can reuse its folded old capacity. The native meter hides
unavailable current capacity, avoiding a stale denominator after model changes.
Those compatibility fallbacks were not copied into the current projection path.

## Settlement visibility

The relay intentionally drains final provider bytes for up to two seconds; the
billing worker also has a minimum receipt age. These barriers remain. Twenty
recent main-run samples excluded title/tag generation; seventeen had their last
ledger entry after completion, with observed differences of approximately
0.929–2.863 seconds. Ledger timestamps are whole seconds, so these differences
can underestimate the real commit time by less than one second.

The old BillingSource read immediately on turn/end, then backed off to
6/12/24/30 seconds if the authoritative receipt was still pending. There is no
existing ledger-commit notification for this reader. The same retained reader
now schedules at most six one-second pending follow-ups after a native turn/end.
Settlement or the next turn clears that budget. A late step/end cannot renew it.
Historical opening, failures, one in-flight request, cancellation and chat/account
checks retain their existing behavior. No second subscriber, fake charge or
whole-history polling was added. One-second spacing is a scheduling bound plus
HTTP/event-loop latency, not a measured production network guarantee.

An earlier log-sequence observation lacked a saved scope association and cannot
establish a precise eight-second delay for one receipt. The retained evidence
states that limitation instead of presenting it as a measured billing delay.

## Real compaction verification

A separate owned headless Session used the shipped 013113 Worker artifact and
the real GPT-6-Astra connection. One streaming native-compaction request and one
continuation both returned HTTP 200/SSE. Durable events were compaction/start,
native-context summary and compaction/end without error. Eight synthetic
messages became two derived messages containing the checkpoint and retained
text. The continuation sent the checkpoint, omitted the archived synthetic
source and preserved three deliberately chosen facts. It completed normally.

Native compaction usage was all zero from upstream. The 4,271 source tokens were
a local estimate, so neither an actual token-reduction percentage nor a cost
saving is claimed. The test verifies successful checkpoint adoption and usable
continuation. Its temporary key, Session, files, container and driver were removed;
main conversations and main-user billing were not modified. A prior production
success is recorded separately from this actual isolated test.

## Existing cleanup error

The post-deployment scan found repeated preexisting cleanup failures, all from
PostgreSQL JSON extraction encountering an unrelated lone surrogate in an owned
context. `_workspace_is_referenced` now restricts by the ordinary owner column,
reads raw TEXT and uses the existing Python JSON decoder. Uncertain references
remain protected; database errors still prohibit deletion. Original context
rows are not rewritten or removed. The existing cleanup queue remains the owner.

A read-only production PostgreSQL check read one such context for the owner of
thirteen queued workspace jobs without a JSON SQL error and confirmed that its
actual root remains protected. It did not call purge or process any cleanup job.

## Checks and limits

- New API receipt normalization and agent-model checks: 131 passed.
- Receipt parser/reader and usage panels: 20 and 48 passed.
- Native Context/TokenMeter checks: 55 passed.
- Cleanup checks: 22 passed, including malformed JSON, unrelated owners,
  protected references, mixed jobs and database failure without purge.
- All twenty allowlisted numeric consume samples preserved inclusive input
  and four-bucket totals. None reported reasoning or total counters, so these
  samples demonstrate the unknown-field path, not a measured nonzero reasoning
  receipt. Explicit reasoning is covered by provider-shaped focused cases.

The first combined billing test invocation ran before the parser changes landed;
its red results are retained. The first DSH packaging attempt found two new test
fixture callback-type errors; only those fixtures were narrowed before rebuilding.
These failures are not relabeled as passes. The earlier full source GUI and
same-fixture loading acceptance belong to the base repair; the additional checks
above cover this follow-up. A complete wider browser lane is not claimed.

Both final builds, offline overlay replay and actual image comparisons passed:
4,897 WebUI files, 881 Worker files and one reused Executor gateway. The final
assembled short-history Trajectory/Chat check submitted no prompts and retained
binding, composer, scroll, draft and model without native follow/create reads.
Its first attempt used the fixture's previous container IP after recreation and
failed before loading; the original report is retained beside the corrected
origin's passing report. This was a fixture-address correction, not a product
code change or replacement history seed. Production main/public version and
image health verification follows the existing immediate activation procedure.

Activation completed and main/public release identities and all five pinned
service health states matched. The post-activation log scan recorded no error
markers, including the old surrogate cleanup failure. The isolated fixture and
its private state were removed, as were two duplicate runtime closures and the
superseded untagged WebUI candidate. Descriptive source, focused regressions,
sanitized evidence, production/recovery images, user data and formal backups
remain. No production data volume was a manual cleanup target.
