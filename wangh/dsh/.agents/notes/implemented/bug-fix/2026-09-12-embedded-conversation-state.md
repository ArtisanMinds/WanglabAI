# Agent Note: Embedded conversation state and model presentation

Status: implemented

English | [中文](2026-09-12-embedded-conversation-state.zh.md)

## Problem

The embedding can mount its renderer before the selected session initializes. Treating that mount as readiness hides an initialization failure behind an inert composer. Independent folder controls, document-wide drop listeners, and creation-time sidebar metadata also leave the displayed conversation inconsistent with the user's latest operation.

## Decision

The host's Folder catalog is the shared Project/workspace picker source. The chat sidebar, workspace page, and embedded conversation picker expose a plus button beside their folder heading. The embedded picker retains that action for empty results and asks the host to open the sidebar's existing creation dialog through an injected callback and a scoped same-origin message. The host validates the current frame, chat, session, and navigation state and respects the existing folder permissions; a locked picker cannot request creation. The shared dialog starts at the owner's main directory and browses nested folders; each new folder retains its parent and workspace binding, while Cancel makes no change. Catalog refreshes preserve parent IDs and full path labels. The conversation-file collection is not a directory-creation target. Folder backgrounds are not exposed. Workspace drops upload to the workspace alone; conversation drops enter the composer attachment workflow. Deleting the active folder clears its selection and panels and creates an unbound draft. Binding responses and embedded messages must still match the current chat, session, and navigation generation.

Each accepted prompt updates conversation activity, while only the first prompt materializes a draft. The backend touches the authenticated owner's chat timestamp without replacing history. Client lists apply monotonic activity timestamps to their existing rows; an unlisted conversation opened through search triggers a bounded list refresh. Pending message replacement hides the edited turn's old reply immediately, preserving earlier turns and durable history. Rejected admission restores the old reply and edited draft; confirmed provider receipts remain the billing authority.

Confirmed conversation token and cache totals share the bill's user/chat scope and deduplicate provider request IDs. Stopped and replaced runs retain their charges; inherited branch receipts are excluded. Complete receipts override native estimates, while missing counters stay unavailable. A queued run's placeholder turn cannot replace earlier turn receipts; durable admission establishes its turn before replacement. This projection reuses the billing response without additional provider queries.

An ended turn exposes recorded usage and time independently of normal answer text. A reasoning-only reply expands in compact process mode and remains copyable, including after interruption. The provider's durable content types remain intact; the presentation does not invent an answer or rewrite billing records.

Renderer mount and successful session activation are separate readiness conditions. Initialization failure reaches the host's error/retry state, and the startup deadline remains active until both conditions hold. If concurrent bootstrap requests create the same target, a failed create rechecks the authoritative list before accepting that target; a target still absent after refresh remains an error.

An embedded retarget to a host-declared blank draft omits the redundant session-list baseline. Existing conversations and read-only inspection keep their authoritative refresh. Native panel dragging publishes the embedding's existing resize signal, suspending conversation-anchor and message-rail measurement until release; unmount clears only a signal owned by that drag. Neither optimization changes session authorization, prompt admission, or visible layout.

The model directory projects the administrator's input/output declarations and the market's published base prices. Its user-scoped revision includes those values. The selector uses explicit modality glyphs and compact price previews instead of inferring capabilities from names. Video is omitted until native input is supported; image-generation routes always accept text prompts. New API's Gemini Pro alias inherits the installed native reasoning map while preserving its request ID.

## Alternatives considered

**Reload the complete embedded page after every operation.** This restores some state at the cost of repeated initialization and interrupted drafts. Session-scoped updates preserve the mounted interface.

**Let both drop handlers process the file.** This creates duplicate uploads and unintentionally attaches workspace files to a message. The drop destination owns the operation.

**Delete history before replacement admission or estimate charges locally.** Admission can fail, and displayed base prices do not describe every settled provider charge. Presentation changes optimistically; durable history and billing keep their existing owners.

## Consequences

The [embedded-controls decision](../feature/2026-08-21-wangh-embedded-conversation-controls.md) continues to govern authorization, workspace isolation, terminal leases, and confirmed usage. The [message-replacement decision](../feature/2026-09-09-inline-message-replacement.md) continues to govern durable replacement. Their folder-upload and pending-display details follow this decision; neither note is fully superseded.

## Verification

Focused checks cover folder ownership, drop regions, deletion and stale bindings, timestamp updates, replacement rollback, concurrent bootstrap recovery, failed initialization, model cache revisions, authorized price projection, and Gemini Low/High request serialization. Source-bundled browser checks cover Chinese/English menus, desktop/mobile layouts, modality colors, hover prices, and outside dismissal without contacting a model provider.
