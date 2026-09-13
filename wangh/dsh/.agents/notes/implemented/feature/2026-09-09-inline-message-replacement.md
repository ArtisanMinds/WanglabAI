# Agent Note: Inline message replacement

Status: implemented

English | [中文](2026-09-09-inline-message-replacement.zh.md)

## Problem

Editing a sent message created a separate sidebar conversation. Users require editing to replace the current conversation while reserving independent navigation for the explicit Branch action.

## Decision

WangH renders an inline editor only on the latest ordinary user message after its turn ends. The neutral editor contains a textarea, Cancel, and Send. Cancel leaves the message unchanged. Send preserves historical images and file references and submits the replacement through normal durable prompt admission. The bottom composer retains its draft and attachments. The client uses the current turn's location; the native before-turn operation rejects earlier user messages and injected context before creating a replacement session.

Leading uploaded-file references render as individual rows above the text bubble, including during inline editing. The shared parser preserves their original prefix for resubmission and copying; presentation shortens only the visible file name. Metadata-confirmed session mentions stay in the text. Constrained row widths and ellipsis keep long names within mobile layouts.

The existing native before-turn fork prepares the replacement history. Its new session id is stored on the AgentRun for recovery, but the owning AgentSession keeps its current history until native prompt admission succeeds. The accepted replacement keeps the OpenWebUI chat id, title, folder, execution directory, and Worker. The browser retargets the resident runtime and subscribes to the new history. A late result cannot navigate away from another selected conversation.

While admission is pending, the edited text appears as a submitted bubble with sending activity, and the old reply after that message is hidden immediately. Rejection restores the old reply and the editor with its text and attachments. Activation of the replacement session refreshes the Host summary, restoring generation activity even when the run starts before the browser subscribes. Blank drafts skip that summary read. The [embedded-state decision](../bug-fix/2026-09-12-embedded-conversation-state.md) governs pending display and accepted activity.

Rejected admission retains the previous history and inline draft. Original native logs, run records, and files remain stored. Charges continue to use the actual New API response. The [persistent branch decision](2026-09-09-persistent-chat-branches.md) still governs explicit branching; this decision supersedes its edit-as-independent-chat behavior.

## Alternatives considered

**Truncate the original log.** This discards the durable source used to inspect prior runs. Publishing a new native history preserves it.

**Publish before admission.** Attachment or model rejection would replace a conversation without accepting its edited message.

## Verification

Focused checks cover latest-turn selection, rejection of older edit anchors, admission ordering, retained chat ownership, original run preservation, inline cancellation and retry, attachment serialization, draft transfer, and late responses after navigation. Candidate browser checks cover streaming and refresh on the unchanged chat route.

## Consequences

Editing changes the visible continuation without adding a sidebar item or reloading the page. It does not undo tools or file changes from earlier runs. Explicit Branch still creates an independent chat.
