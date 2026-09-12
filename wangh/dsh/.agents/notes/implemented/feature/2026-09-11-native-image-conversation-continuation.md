# Agent Note: Native image conversations and owned history import

Status: implemented

English | [中文](2026-09-11-native-image-conversation-continuation.zh.md)

## Problem

Image models selected a separate OpenWebUI renderer, and historical chats had no DSH history. A successful interface switch could therefore present an empty conversation. Creating a live Agent for every migrated chat also makes bulk migration retain unnecessary runtime state. Stopping a reply left a short cancellation interval in which editing and resending the latest message was rejected.

## Decision

Image history distinguishes real user messages from plugin-authored `user` messages by source. Runtime snapshots otherwise become the latest apparent instruction and displace the drawing request. The adapter excludes injected context, system instructions, reasoning, tools, and replay metadata from image input. The run binding suppresses dynamic runtime providers until replacement or matching-owner release, using the existing scoped SystemPrompt effect. The host skips image-run tool loading and the final subagent scan.

Image conversations use the resident DSH surface and the authorized WangH relay. Switching image models keeps the same controls mounted. The adapter trims history to the previous turn and current input before loading attachment bytes; the relay keeps that turn's text and last image, delegates generation to OpenWebUI provider adapters, and saves original returned bytes through the native file service. Saved files keep their chat association, original download route, and selected workspace destination. Image runs expose no model tools. This supersedes only the separate image-renderer choice in [Run Model Admission and Native Search](../architecture/2026-09-07-run-model-admission-and-native-search.md); its execution ownership, admission, and provider-selection rules remain active.

The authenticated `POST /api/v1/wanglab/dsh/chats/{chat_id}/_wangh/import-history` accepts only an existing chat id. The server checks ownership and projects the active message branch into balanced Session events under `history-060-{chat_id}`. An available authorized model becomes the continuation choice; a missing old model does not prevent reading history. Message ids, saved image/file references, timestamps, and recorded model identities are retained. Historical usage is not emitted again as new DSH usage. Reopening an imported chat reads its metadata and binding without loading the original history JSON or model catalog again.

User images backed by existing files become native `ImageAttachmentRef` blocks. The WangH attachment provider resolves those references through the authenticated internal gateway and delegates ordinary uploads to DSH's local attachment store. Original bytes remain in OpenWebUI storage. Embedded base64 images are registered once through the same file service using deterministic identities, while the source Chat JSON remains intact. Assistant images retain the existing image relay's file links because the model adapter does not accept assistant image blocks. Historical documents use the shared sent-file cards and preview bridge; saved extracted text enters the durable context once per file, presented as a localized File contents disclosure.

The private `session.importHistory` RPC validates a detached Session through `SessionStore.prepare` and uses the existing persistence coordinator's `create` and `append` operations. Import does not publish a Session, activate an Agent, or start an executor. Calls for one identity serialize before reading or writing; different identities can progress independently. An identical stored prefix is reused, while mismatched history or creation settings return a conflict. If the first append fails, the import retains its exact validated batch and lazy registration for retry and releases that batch after successful persistence. The header listing is shared across a batch of imports. Only after durability does WangH atomically add the Chat marker, AgentSession binding, and missing ChatFile associations, checking that the source history and folder have not changed. File associations cover all stored branches and top-level attachments, including registered inline images. The complete original Chat JSON, inactive branches, attachments, and billing remain stored. The browser proxy denies direct history-import RPCs.

Streaming adapters preserve the actual returned model and response id. Receipt settlement continues through the adapter's final usage message, including cancellation cleanup; a usage-only wrapper cannot replace the provider identity. Latest-message replacement waits for cancellation settlement before admitting the edited prompt. The existing same-chat replacement behavior remains owned by the [inline replacement decision](2026-09-09-inline-message-replacement.md).

## Alternatives considered

**Create an empty DSH session for a legacy image chat.** This loses the visible history and the prior image needed by the next edit request.

**Let the browser upload arbitrary Session events.** The browser would become the history authority and could inject events unrelated to its owned chat. The server reads the existing record itself.

**Replace original history or copy all images into a second store.** Existing file references already identify authorized original bytes. Retaining them avoids duplicate storage and preserves the native record for diagnosis.

**Activate an Agent to persist every imported chat.** Session validation and durable persistence are already independent of Agent creation. Activating agents adds preset, runtime, and executor work to a data import and retains resources for conversations nobody has opened.

## Verification

Focused tests cover active-branch projection, interrupted tails, source preservation, atomic binding, concurrent source changes, original-file ownership, native image references, inline image registration, associations across branches, extracted-text deduplication, lightweight reopening, model-independent import, RPC blocking, native seed validation, simultaneous imports, persistence failure and retry, cold continuation, and returned model identity. Runtime attachment tests exercise the authenticated gateway and original-byte response. Existing image-relay and stop/edit checks cover settlement and original file downloads. Browser acceptance belongs to the release task.

## Consequences

Historical chats continue in the same interface without repeating old charges or creating another chat. An unmigrated chat's first open waits for one durable import. A failure leaves the native record intact; an imported Session is retained if the later database binding fails. Missing original files and expired external URLs are not restored or replaced by the import. Only the selected branch enters DSH; the full original tree remains in Chat storage. Historical document references support preview and saved extracted context but are not materialized as Executor filesystem paths for editing. First-write retry relies on the existing coordinator's atomic materialization; cross-process writer exclusion remains the deployment's responsibility.
