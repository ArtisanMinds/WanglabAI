# Agent Note: Conversation permission changes with persistent terminals

Status: implemented

English | [中文](2026-09-13-conversation-permission-switch.zh.md)

## Problem

A persistent terminal retains the sandbox it was launched with. The terminal guard therefore rejects a permission change until that process is closed, including an apparently idle shell. Browser terminals keyed only by project directory also let two conversations share a process despite having separate permission selections.

## Decision

The [permission service](../../../../packages/interaction/permission-presets/README.md) uses the Agent's existing maintenance lifecycle. The picker calls an explicit RPC, leaves its selection unchanged until commit, and uses the existing dialog when live resources need to stop. Fully exited terminals are released automatically. A live quiet shell still requires consent because foreground inactivity does not prove the absence of background work.

Confirmed cleanup waits for exactly the addressed Agent's jobs and terminals. The [terminal registry](../../../../packages/terminal/terminal/README.md) prevents new spawns and sends during cleanup. Sandbox and approval setters remain authoritative, and the sandbox guard remains enabled. Failure or cancellation prevents the permission commit. The model receives a logged terminal-reset notice after success.

WanglabAI browser terminal identities include user, conversation, and workspace. The gateway coordinates their deletion with lease creation across workers and releases leases only after successful process cleanup. Cached tabs retain their original conversation when navigating between shared project directories. Files remain shared independently of process ownership.

Market mode and terminal-permission defaults use authenticated per-user settings and the shared segmented control. The one-time initialization sets Chat as every user's default while retaining their custom modes and other preferences. Later selections affect fresh conversations only. Full access uses the existing confirmation dialog; resuming a Session preserves its logged permissions. The existing mode roster refresh accepts only the same-origin parent notification, preserving existing conversations and explicit staged choices. Historical permission results use the current locale's built-in preset labels.

Embedded Full access confirmation belongs to OpenWebUI's shared `FullAccessConfirmation`, which composes the existing `ConfirmDialog`. General Settings and the conversation picker share its acknowledgement, actions, geometry, and translations. Their descriptions distinguish new-conversation defaults from current-conversation terminal cleanup. The iframe callback accepts only a correlated same-origin parent response; navigation, unmounting, or becoming busy cancels the request before permission submission. This uses no polling or server request before consent. Standalone DSH retains the native risk dialog.

## Alternatives considered

Removing the sandbox guard would let a terminal keep broader access after the UI displays a restricted mode. Automatically closing every quiet shell could discard unobserved background work. Reusing the existing maintenance lifecycle avoids an additional prompt queue or lifecycle controller.

## Verification

Focused checks cover consent, awaited cleanup, failed cleanup retaining permissions, exact-owner isolation, rejected cross-conversation RPCs, native picker state, and independent user defaults. No live model request or deployment is needed for these checks.
