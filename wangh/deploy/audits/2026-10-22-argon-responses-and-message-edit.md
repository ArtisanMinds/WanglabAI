# Argon Responses and edited-message selection

The Argon routing and reasoning policy below is historical. See
[the 2026-11-05 native Gemini correction](2026-11-05-gemini-native-reasoning.md)
for the replacement source configuration and current probe results.

## Verified gateway contract

On 2026-10-22, `gemini-4-argon` completed streamed requests through both
`/v1/chat/completions` and `/v1/responses`. The deployed model already belongs
to a Responses connection; the requested configuration keeps that protocol.
Responses sends the effort as `reasoning.effort`, with text in
`input[].content[]` entries of type `input_text`.

The gateway accepted `minimal`, `low`, `medium`, `high`, and `xhigh`. Each probe
returned the expected arithmetic answer and completed normally. It rejected
an invalid effort. A separate `none` probe still returned reasoning tokens;
the configured menu therefore contains only the five requested thinking
levels. Gateway acceptance does not establish five distinct native compute
budgets. The existing `WANGLAB_MODEL_REASONING_OVERRIDES` mechanism supplies
the same map to the selectable directory and execution profile. This map is
catalog-identity scoped; a future native Google route needs its own validation.

New API's pricing endpoint reports `quota_type=0`, `model_ratio=1`, and
`completion_ratio=5`. The existing price projection yields input **$2** and
output **$10** per million tokens. The published price table now contains this
entry for both the market and model selector.

## Edited-message behavior

An edit previously carried the message and checkpoint without the current
model selection. Forking restored the historical pending selection, whose
old effort could override the replacement run's model binding.

The edit request now captures the current projection's next selection, or its
last-used selection when no next choice exists. The normal authorization path
resolves that snapshot before admission. The queue preserves it, and the
replacement run uses the snapshot instead of a later account preference.
After binding the run-owned provider, the worker uses the existing
`session.selectModel` operation before submitting the replacement prompt.
Attachment ownership, workspace checks, historical lineage, and the accepted
run's recovery path retain their existing behavior.

## Validation

- Focused edit, admission, reasoning, and attachment backend tests: 139 passed.
- Current-selection client and user-message edit tests: 25 passed.
- Pricing and deployment reasoning-policy tests: 25 passed.
- GUI client/host unit suite: 638 files, 10,357 passed, one skipped.
- UI-chat client typecheck and bundle: passed.
- Isolated assembled browser: initial model A/low, edit with A/high, and edit
  with model B/medium all reached the mock provider with the requested values.
  All three native sessions remained interactive. The final run had no page
  errors, console errors, failed requests, or external requests.
- Candidate worker packaging: exact runtime files, preserved factory roster,
  and isolated entrypoint/session/stream smoke passed.

The assembled acceptance also caught a packaging error before deployment:
reusing the old host browser build with a new runtime build hash caused a
reload loop. The final candidate rebuilds the host assets with the matching
hash and retains prior immutable assets. The corrected assembled run loaded
the host document once.

Build and verification evidence is retained under
`/home/wanglab/.cache/wanglabai/builds/0.8.1-20261022-012245/`.
Gateway probe evidence is retained under
`/home/wanglab/.cache/wanglabai/investigations/20261022-argon-edit/`.

## Production verification

Release `0.8.1-20261022-012245` is deployed to WebUI and all four DSH workers.
The public version endpoint and health check passed. The live model catalog
resolves Argon to `openai-responses` with the five configured efforts. The
authenticated market price endpoint and model selector projection both return
input $2/output $10 per million tokens in USD. Startup logs contained no
targeted errors after the cutover.

The rollout checked running requests, queued work, and compactions before each
service update. All three existing production Executor identities, start times,
mounts, and resource limits remained unchanged. The isolated acceptance
containers, their private test data, and the superseded candidate image were
removed. Release Markdown and `subproject` source were not modified.
