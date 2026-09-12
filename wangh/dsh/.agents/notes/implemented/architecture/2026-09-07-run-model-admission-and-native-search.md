# Agent Note: Run Model Admission and Native Search

Status: implemented

English | [中文](2026-09-07-run-model-admission-and-native-search.zh.md)

## Problem

WangH's public model catalog contains credential-free routes, while execution uses short-lived authorized routes on shared workers. A model-selection refresh could replace an active run's route with a catalog route and fail credential resolution. Queue insertion also preceded native prompt validation, so the browser could clear an image submission and show no reply when the selected model rejected it. Search routed through a shared neutral provider despite the user's choice of native model protocol.

## Decision

The executor binds its provider/model with an owner-scoped `session.bindModel` operation, independent of the public model selection. A different public selection applies to a later run; choosing the same model can update its supported reasoning effort. Matching-owner release prevents an older run's cleanup from clearing a new binding. The public WangH proxy denies this internal RPC. Binding covers ordinary prompts, automatic compaction, and manual compaction.

Native prompt acceptance produces a durable admission receipt. The browser submission waits for that receipt and receives the original structured validation error on rejection. Title generation follows native acceptance. Navigation stops the HTTP wait without cancelling execution already accepted by the queue; worker failure remains visible to a waiting caller. Image preflight reads the administrator's actual model modalities and preserves the submitted draft on rejection.

The selection directory carries the same administrator-declared input modalities as the runtime route, and image-input support appears directly on its model row. Authorized drawing models use the DSH surface and the native OpenWebUI image relay. The [image continuation decision](../feature/2026-09-11-native-image-conversation-continuation.md) supersedes the earlier separate-renderer choice and owns legacy image-history import.

WangH explicitly selects the hosted search provider. It sends the run's exact model through its configured native protocol and checks search evidence before publishing results. Search and Fetch remain independent tools. Unsupported protocols, missing search evidence, and provider failures do not dispatch another model or neutral retrieval operation. This supersedes the search-provider decision in [Provider-Neutral WangH Search](2026-08-23-provider-neutral-wangh-search.md); that note remains authoritative for adjacent Anthropic user-role normalization and embedded catalog invalidation.

Native search follows provider tools rather than a common function name: Responses uses `web_search`, Messages uses `web_search_20250305`, and Gemini uses `googleSearch`. DeepSeek supports Messages and Responses; its Chat Completions route searches through Messages with the same model. Ordinary Chat Completions function schemas, including Pi's portable tools, do not provide a search engine. Fetch follows DSH/OpenCode's independent HTTP retrieval model. Hosted search rejects alternate-model credentials and distinguishes failed or token-limited Responses requests from an unsupported protocol.

Moonshot's documented built-in `$web_search` loop and Zhipu's native `web_search` Chat Completions extension use their selected model through the run-scoped relay. Kimi assistant reasoning and tool arguments remain intact across continuations; Zhipu sources come from the provider's `web_search` response field. Moonshot recommends Formula API for K3, but that separate tool endpoint is not presumed available through New API; the implemented built-in path follows its documented Completions protocol.

Compaction uses the selected model's adapter and a standalone summary request without callable tools. The default summarizer parses its requested Markdown sections before replacing history; refusal prose or incomplete sections cannot become a checkpoint. Pi cache retention is disabled for this request because it does not share the conversation prefix. Native OpenAI encrypted compaction is not advertised: supporting it requires preserving and replaying the complete returned response window, and the candidate endpoint currently rejects the probe. A model named `codex-auto-review` does not establish that capability.

Administrator model settings keep full context capacity, automatic-compaction threshold, recommended output, and maximum output distinct. The native route carries the actual context capacity and an optional absolute pressure threshold; ratio retention scales with that pressure budget. This prevents early compaction preferences from misreporting model capacity. The output recommendation becomes a request default, while maximum output bounds explicit requests and leaves smaller metadata-task budgets intact.

File presentation shares DSH's category glyphs, viewport-triggered grammars, and incremental streaming-code renderer. These are selective ports from upstream `d347e703908d0406b7a7ef80e3a0e594d86b2215`; the vendored package baseline remains `141eb6f... / 0.1.0-rc.10`. HTML keeps an opaque sandbox and offers explicit preview, source, fullscreen, and exit actions.

## Alternatives considered

**Provision the catalog placeholder credential.** A catalog describes selectable models; it is not a user's authorized execution route. Supplying the placeholder would obscure run ownership and widen access to a shared profile.

**Acknowledge queue insertion as prompt acceptance.** Attachment and model validation happen in the native host. A queue acknowledgement alone cannot tell the browser that its input entered the transcript.

**Retry failed native search through neutral retrieval.** This changes provider, evidence, and billing after a model has been selected. Explicit unsupported or upstream errors preserve that choice; a standalone deployment may still configure a neutral provider directly.

**Treat `codex-auto-review` as a compression API.** Codex uses this name for approval review. Endpoint behavior and complete opaque-item persistence are required before enabling native compression; the name alone proves neither.

## Consequences

Model switching cannot remove active run credentials, and rejected image submissions remain actionable. Admission adds a queue/worker wait before the browser clears input. Accepted execution can continue after navigation, so durable run status remains necessary for recovery.

Hosted search incurs an auxiliary model request and depends on gateway support for that protocol. Ordinary Chat Completions has no common hosted-search operation in this implementation. Returned usage and charges remain upstream data. Generic summaries remain available when native encrypted compaction is unavailable; failures and incomplete summaries leave the original history intact.

Incremental highlighting preserves existing code DOM and avoids work for distant blocks, without changing model context. HTML relative local assets remain unsupported by the opaque preview. Focused admission, binding, search-protocol, compaction, and rendering tests complement assembled Web replay and candidate browser checks.
