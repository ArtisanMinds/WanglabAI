# Agent Note: Remove per-message ratings and notes

Status: implemented

English | [中文](2026-08-23-remove-per-message-feedback.zh.md)

## Problem

Editable positive or negative ratings with an optional note were introduced as a separate local sidecar because the existing `/feedback` command records an immutable Session-level event that may release telemetry. Keeping the two concerns separate protected model history and telemetry consent, but the per-message capability also required its own storage records, optimistic concurrency, Host Remote operations, client controller, assistant-action controls, styling, and lifecycle tests.

WangH does not consume per-message ratings or notes. In its embedded conversation surface, the extra action appeared as an unrelated annotation control beside model-owned actions, duplicated visual identity, introduced RPC and startup work, and retained a capability that the product does not administer or export. Hiding only the control would leave the storage and wire contracts active and keep their maintenance cost.

## Decision

The shipped DSH tree contains no per-message rating or note capability. Its sidecar service and storage format, Host Remote namespace, client controller and action contribution, Web composition rows, generated API entries, documentation, snapshots, and behavior tests are absent. No compatibility loader or migration reads the retired records, and no Session event replaces them. The `/feedback` command and its immutable `feedback/record` event remain independent and unchanged.

This note consolidates the retired sidecar, Web surface, and anchored note-editor decisions. The removed design provided per-message compare-and-set updates, conflict recovery, reconnect-safe controller state, and an accessible portal-based editor that avoided overflowing the assistant action row. Those properties are intentionally given up with the capability rather than preserved as unused framework.

## Alternatives considered

**Hide the annotation action but retain the service and Remote operations.** This would remove the visible symptom while continuing to load and publish an unsupported storage and wire API. It would also leave generated catalogs and package relationships that no current consumer needs.

**Disable the packages only in WangH composition.** This would keep dead implementation and tests in every source sync and build. The pre-release repository permits coordinated removal, so a configuration tombstone has no compatibility benefit.

**Keep the persisted rows for a possible future UI.** Without a current data owner, retention and multi-writer policy cannot be specified honestly. A future feature must make an explicit migration or discard decision against the then-current product rather than inheriting an unserved format.

## Consequences

The conversation action row no longer exposes annotation, rating, or note controls, and DSH performs no related storage or Remote initialization. WangH gives up editable per-message human feedback, including the former optimistic-concurrency and anchored-editor behavior. Session-level command feedback remains available for its existing telemetry-aware purpose.

Reintroduction requires a concrete product consumer and a complete capability decision: durable authority, telemetry relationship, update and delete semantics, multi-writer behavior, Remote API, client lifecycle, accessible narrow-viewport presentation, migration policy, and assembled tests must land together. Restoring only the UI or only the sidecar would recreate the split ownership this removal eliminates.

## Testing

Package-graph, generated-catalog, TypeScript configuration, documentation, and assembled Web checks reject references to the removed packages and Remote namespace. Candidate browser coverage verifies that the assistant action row contains no annotation control while ordinary command feedback remains independently composed.
