# Agent Note: Native administrator conversation inspection

Status: implemented

English | [中文](2026-09-13-native-admin-inspection.zh.md)

## Problem

Flattening a native conversation into assistant messages loses turn grouping, tool presentation, compaction, and usage. Administrators need the same recorded content that a conversation participant sees.

## Decision

The administrator viewer uses the [native conversation renderer](../../../../packages/client/ui-conversation/README.md) with the [runtime's read-only embedding](../../../../packages/client/runtime/README.md). WanglabAI authorizes each request and forwards unmodified native history from the assigned Worker. Its single-session list avoids scanning other conversations; paged history and session-scoped events keep the latest content available.

The Host denies mutation RPCs and cross-session reads. Inspection has separate browser storage, hides message and workspace writes, and preserves existing file preview controls. The embedded Chat and Inspect tabs remain visible so entering Inspect always has a return path; the Host owns the displayed title. Shared static bundles do not carry private conversation data.

## Alternatives considered

**Extending the flattened renderer** duplicates native tool and turn projection logic and continues to diverge when new renderers arrive.

**Embedding the ordinary writable endpoint** exposes prompt, model, and workspace operations during inspection. Hiding its composer alone cannot enforce read-only access.

## Consequences

The viewer follows the native UI and requires matching Host and client artifacts. Focused checks cover native history preservation, owner isolation, mutation denial, bootstrap, and missing write controls. Preview navigation does not submit model requests or modify the inspected conversation.
