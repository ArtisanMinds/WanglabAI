# Agent Note: Persistent conversation branches and sent-message editing

Status: implemented

English | [中文](2026-09-09-persistent-chat-branches.zh.md)

## Problem

A native DSH fork had no independent OpenWebUI chat row. The browser could open the child inside its parent's scoped route, but sidebar navigation and refresh still selected the parent. Sent user messages had no working Edit action, and fork failures were silently ignored.

## Decision

After a successful native fork, WangH commits the child Chat and AgentSession together. The native child id also names its OpenWebUI chat. The source user, folder, project, model route, execution directory, and actual Worker assignment are preserved; live run state and credentials are not copied. The source transcript remains in DSH. No new database, Workspace copy, or Terminal process is created.

The publishing transaction locks the source chat and copies its file links, including legacy attachments recorded only in messages or file metadata. Deleting either chat retains uploads, generated images, and the shared execution directory while another chat still references them. Physical cleanup rechecks surviving references before removing files or the directory.

The browser publishes the saved child to its embedding host. The host validates the current frame and session, reads the owned chat to verify its source, and navigates through the resident iframe's existing rebind flow. The host assigns a title such as `Invoice - (1)` using the next unused number in that user's titles; nested forks retain the base title. PostgreSQL serializes title allocation per user in the publishing transaction. This OpenWebUI title stays authoritative. Persistence failures are reported before navigation. This supplies the capability required by the [edit-stub removal decision](../simplification/2026-07-31-drop-user-message-edit-stub.md), whose rejection of dead controls and queue-editor reuse remains applicable.

Native `session.fork` accepts mutually exclusive `atSeq` and `beforeSeq`. The first includes the selected completed turn; the second excludes the latest user turn. Explicit Branch publishes an independent chat. The [inline replacement decision](2026-09-09-inline-message-replacement.md) supersedes the use of independent chats for editing and owns the same-chat replacement behavior.

## Alternatives considered

**Replace the source message.** This requires rewriting already-consumed history. A branch retains the original transcript.

**Use `atSeq - 1`.** Native through-turn forks round forward and can still include the edited message. The explicit before-turn option defines the intended cut.

**Rebuild transcript JSON in OpenWebUI.** This creates a second history authority. History operations remain in DSH.

## Verification

Focused checks cover first and later turn cuts, rejected anchors, atomic chat and binding persistence, owner rejection, visible save errors, retained source drafts and attachments, and frame-origin/session validation. The host and conversation TypeScript projects compile. Candidate browser verification is performed by the main release task.

## Consequences

Branches have durable independent navigation while sharing their selected working directory. Consumed steering remains read-only; pending queue editing retains its existing behavior. A native child already created before a storage failure is retained for diagnosis, and the UI reports the failure without deleting user state. Editing follows the linked replacement decision.
