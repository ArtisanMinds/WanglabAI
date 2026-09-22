# Agent Note: Model-request image copies preserve original files

Status: implemented

English | [中文](2026-09-16-image-request-copies.zh.md)

## Problem

The provider's 2000px bound rejected ordinary uploaded screenshots during source admission, before inference. Repeating the same rejected prompt cannot correct its dimensions. Replacing uploaded originals would also reduce preview and download fidelity.

## Decision

The [attachment service](../../../../packages/attachment/attachment/README.md) separates verified original reads from model-request preparation, following the upstream attachment-local design. Both model adapters resolve prepared bytes and their actual MIME type. The [local provider](../../../../packages/attachment/attachment-local/README.md) owns deterministic resizing and a regenerable private cache. Logged original references remain unchanged. Source admission retains the [dimension policy](2026-08-17-image-dimension-admission-limit.md), with a larger default separate from request limits.

## Alternatives considered

**Retry the rejected request.** Dimension validation is deterministic and occurs before inference; another unchanged attempt cannot succeed.

**Resize the durable original.** This loses the user's original file and changes preview and download semantics.

**Only raise admission limits.** The next model request would still contain oversized bytes. Preparation belongs to the attachment provider shared by both adapters.

## Consequences

Preparation costs CPU once per original and policy, then reuses the cached copy. Copies cannot exceed original encoded sizes, keeping the existing whole-request accounting conservative. Failed local encoding starts no model request; upstream authentication and group-disable errors retain their existing failure behavior. Local tests cover original-byte preservation, bounded copies, cache regeneration, orientation, transparency, cancellation and adapter serialization. Verification uses no paid inference.
