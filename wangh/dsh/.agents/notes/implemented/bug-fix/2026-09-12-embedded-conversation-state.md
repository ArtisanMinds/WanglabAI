# Agent Note: Embedded conversation state

Status: implemented

English | [中文](2026-09-12-embedded-conversation-state.zh.md)

## Problem

Concurrent blank-session creation and directory reads can display a worker default before the user's selected model. Late messages from another Session can then overwrite the embedding's selection. Reopening a conversation also loses earlier reply charges when a summary contains only the latest turn.

## Decision

The Host serializes draft creation, directory reads, and model selection for each owned draft. Model messages carry their Session ID; the embedding accepts only the current Session outside navigation and retains each user's blank-draft model. Title events update the header and sidebar directly, with the latest event taking precedence over older list responses. Saved-chat ownership queries run outside the asynchronous request loop.

Saved routes with a draft prefix still require their persisted owner. New draft native IDs derive from the authenticated user and workspace, so reusing another user's browser route cannot address that user's Session on a shared worker.

The billing response carries confirmed costs for every visible turn. Editing a turn replaces its visible suffix, while all receipts remain in the conversation total. Missing receipts produce no charge label or trailing separator. System Chat labels use blue and Work labels use orange across headers and menus, including roster loading.

## Alternatives considered

Refreshing the full sidebar after every title event creates extra requests and lets stale responses replace current titles. Updating the affected entries preserves immediate event ordering. Estimating missing reply charges from tokens would disagree with the billing authority; only confirmed New API receipts provide amounts.

## Verification

Focused tests cover draft serialization, Session-scoped messages, restored reply charges, and edited suffixes. Browser checks cover visible colors, title propagation, and conversation switching. Read-only access checks use an ordinary user's identity to probe foreign chats, files, and workspace paths. No paid model request is required.

## Consequences

The embedding and native client keep their existing ownership of navigation and Session state. Per-draft serialization does not block independent conversations. Billing responses grow with the number of visible turns and avoid a request for each reply.
