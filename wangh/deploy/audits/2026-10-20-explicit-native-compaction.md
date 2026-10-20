# Explicit native compaction

The reported conversation contained two rejected native compaction attempts. The first estimated 921,893 framed tokens against 99,634 shadowed tokens; after the estimator correction the second still estimated 230,290 against 99,634. The rejection preserved the original history. The earlier estimate change and visible progress indicator did not establish that this upstream request produced a usable replacement.

The localized adapter had sent ordinary Responses generation with `context_management` and an arbitrary 16-token output cap. Automatic context management can compact and then continue ordinary generation. The updated adapter instead appends the explicit `compaction_trigger` input item, following the existing Codex and OpenCode implementations in the read-only reference repositories. It retains the current serializer, route identity, checkpoint replay, shrink validation, cancellation, billing and unsupported-operation fallback. No context threshold, model selection, image handling or token-meter implementation changed in this release.

## Evidence

A private read-only copy of the actual failing history was projected through the existing Loader, AgentLoop, BasicCompaction and Pi adapter. The resulting 317-item request was sent to the same upstream Responses route and model. It completed in 71.678 seconds with one native compaction item containing 34,188 encrypted bytes. Upstream usage was 322,651 input tokens and 4,653 output tokens.

A separate continuation sent only that actual checkpoint, the original system instructions and a short question about facts in the earlier conversation. The upstream completed in 7.374 seconds, reporting 3,279 input tokens and 13 output tokens, and correctly answered `31.36 ms，39.31 ms`. The observed input decrease is approximately 99.0 percent. These are actual upstream measurements rather than ciphertext estimates.

The actual checkpoint was then fed into the isolated Loader composition. It committed a replacement covering 273 original surface items, passed the existing shrink validation, and produced an identical message surface after session replay. Every original source event remained unchanged. The native checkpoint estimate was 2,849 tokens. The pre-continuation meter projection decreased from 194,960 to 98,183 tokens; it still carries the previous measured-usage baseline until a new model request supplies actual usage. That projection is distinct from the 3,279 tokens measured by the live continuation.

All upstream and session tests were isolated: no production conversation events, files or attachments were changed. Private history, ciphertext and credentials are excluded from this audit.

## Validation and release

The native adapter and basic compaction source tests passed all 149 cases. Changed source/spec lint, bilingual README pairing and `git diff --check` passed. The actual candidate Worker image passed Loader/AgentLoop manual compaction followed by an answer, automatic compaction followed by an answer, and non-shrinking rejection with unchanged original history. It also committed and replayed the actual failing-history checkpoint. Packaged Worker and isolated WebUI startup smokes passed. Full GUI and web replay are not represented as passing; their previously recorded unrelated failures remain outside this backend protocol fix.

The candidate is `0.8.0-20261020-034000`, based on deployed `0.8.0-20261020-030200`. Only `llm-pi-ai/lib/index.js` is replaced in the Worker. The WebUI is rebuilt with the matching deployment id, preserving previous immutable assets. Version remains `0.8.0`; `version.ms` and `VERSION_NOTES.md` are unchanged.

Detailed evidence: `/home/wanglab/.cache/wanglabai/diagnostics/20261020-compaction-failure/` and `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261020-034000/`.

The candidate was deployed under the existing direct-update authorization. All five services are healthy with zero restarts and no OOM; startup logs had no ERROR, traceback, uncaught exception or HTTP 5xx matches. Production HTML/assets, authentication, session lists, model catalogs, history reads and WebSocket ping passed. All four Workers matched the corrected native Host bundle hash. All persistent mounts and memory/swap limits were verified unchanged; the existing Executor container, image and start time were preserved.

Verification covered 28,935 Worker files and 7,406 WebUI build files, with exactly one changed Worker Host bundle. The 84 client artifacts and 73 dynamic factories retained their roster and module requests. The 19,827 frozen product inputs and 13,112 generated working-tree files remained unchanged.

The read-only post-restart probes also recorded cold session-list calls around 1.55–1.63 seconds and first history reads of 3–1,190 milliseconds. This protocol correction does not claim to solve the separately reported navigation latency.
