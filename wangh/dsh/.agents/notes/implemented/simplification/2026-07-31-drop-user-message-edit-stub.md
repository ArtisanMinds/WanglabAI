# Agent Note: Drop the user-message edit stub

Status: implemented

English | [中文](2026-07-31-drop-user-message-edit-stub.zh.md)

## Problem

The user bubble's IconActions row carried an edit button beside copy and branch. Nothing backed it: the control had no click handler, no client mutation, and no host operation for resending an edited message. A user who found it saw an affordance the product cannot honor.

## Decision

The unimplemented edit prop and button are removed together. An edit control requires an actual operation on a settled message, not just a prop or visual affordance. The [persistent branch decision](../feature/2026-09-09-persistent-chat-branches.md) supplies that operation and supersedes the absence of editing; this note retains the rejection of nonfunctional controls and queue-editor reuse.

The common locale keeps its generic `edit` term, which is shared vocabulary rather than this component's copy.

The required capability includes a client action for the settled user message and host behavior defining its effect on the turn that already consumed it.

## Alternatives considered

**Disable the button with a tooltip.** A visible-but-dead control still advertises editing and costs the same explaining; removal is the honest state.

**Wire it to the queue editor.** The queue edits a message that has not been sent. A settled user message is already in the transcript and in the model's context, so reusing that editor would silently mean something else.

## Consequences

The action row advertises only operations it can execute. Its prop-based composition permits editing when the client and host operation exists; the linked branch decision owns its durable semantics.
