# Native compaction context estimation

The localized Responses adapter now reuses Codex's model-visible byte accounting instead of pricing the complete retained output JSON at three characters per token. Source references are `subproject/codex/codex-rs/protocol/src/protocol.rs` (`estimate_compaction_content_length`) and `subproject/codex/codex-rs/core/src/context_manager/history.rs` (per-item content accounting). The reference repositories are unchanged.

Encrypted compaction content normalizes threefold payload growth before the four-byte token heuristic. Retained plaintext, encrypted reasoning, and complete tool call/result content receive their own prices. Known transport metadata and outer JSON escaping do not contribute to those content prices. Unknown and multimodal content retains conservative JSON accounting; image processing is unchanged. The request, billing usage, latest-checkpoint selection, and replay output remain unchanged. Persisted older checkpoint prices are not rewritten.

The previous real failure reported 921,893 estimated framed tokens against 99,634 shadowed tokens. Its failed native output was not persisted, so its exact composition and corrected estimate remain unverified. This change does not guarantee that particular response will shrink. The Codex heuristic can underestimate older checkpoints without replay caches. The existing shrink check still rejects a replacement whose estimated framed price does not decrease and preserves the original surface.

## Verification

- Six relevant source spec files passed: 194 tests initially. After adding the native non-shrinking regression, the two affected spec files passed all 148 tests, covering 195 distinct relevant tests across the six files.
- Changed Pi source/spec lint, private Host typecheck and bundle, bilingual README pairing, and `git diff --check` passed.
- Actual candidate Worker image, isolated Loader composition and AgentLoop, with a local HTTP provider substitute: manual compaction then answer, automatic compaction then answer, and rejection of a non-shrinking native result all passed. A 600,000-byte synthetic checkpoint plus retained text priced at 50,090 context tokens; billed output remained 16. Continuation replayed the unchanged native items. A 1,500,000-byte synthetic checkpoint remained too large and preserved the original history without a second fallback request. These are not live upstream token measurements.
- Packaged Worker entrypoint, health, authentication, create/rename/history/search, and WebSocket smoke passed without production mounts. All 84 client artifacts and 73 dynamic factories retained their roster and external module requests.
- Full manifests: 28,935 Worker files verified, exactly one changed Host bundle (`llm-pi-ai/lib/index.js`); 7,118 WebUI build files verified, previous immutable assets retained. All 13,112 recorded generated working-tree files remained unchanged.
- Full Web replay was not rerun for this backend estimate change. The previously recorded unrelated Host test-fixture type failures are not represented as passing.

## Release

Build `0.8.0-20261020-024500` uses the preceding deployed images as its baseline and replaces only the Pi Host bundle in the Worker. The WebUI shell was rebuilt with the matching deployment id. Version remains `0.8.0`; `version.ms` and `VERSION_NOTES.md` are unchanged.

The existing direct-update authorization was applied. Only WebUI and four fixed Workers were recreated; all persistent mounts and memory/swap limits were verified unchanged, and Executor images/configuration were preserved. All five services passed health checks with zero restarts and no OOM. Startup logs contained no ERROR, traceback, HTTP 5xx, or uncaught exception matches. Production HTML/assets, auth, session list/catalog/history, WebSocket, and the deployed Pi bundle hashes were checked without writing conversation data.

Detailed build, image, composition, preservation, and runtime evidence: `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261020-024500/`.
