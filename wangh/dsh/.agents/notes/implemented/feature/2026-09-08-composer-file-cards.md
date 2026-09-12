# Agent Note: Composer file cards preserve workspace references

Status: implemented

English | [中文](2026-09-08-composer-file-cards.zh.md)

## Problem

Long uploaded filenames can dominate the editable draft and escape a sent-message bubble. A user also needs to inspect a document before sending it, detach an accidental attachment, and recover a rejected submission without reconstructing its files. Shortening the stored path would make the interface easier to fit but break the model's file reference and conversation replay.

## Decision

The session input owns file metadata separately from editable text. Workspace attachments retain their complete paths and existing reference-codec values; cached composer uploads acquire those paths through the [staging decision](2026-09-09-composer-attachment-staging.md). The chat store persists attachment metadata with the draft; the input's admission transaction serializes prepared references before the editable text and clears them only after Host acceptance. Rejection preserves text, files, and images. A file-only draft follows the same transaction. Slash commands refuse ordinary file attachments because their handlers do not declare a file-input protocol.

The existing attachment slot renders image thumbnails and compact file cards. A card uses the shared file-category icon, one ellipsized filename, an extension label, and an independent detach control. Preview resolves relative paths against the owning session's cwd and opens the shared Workspace viewer through the strict-session store actions. No preview renderer or file-opening transport is duplicated. Sent references elide only their display labels; preview and copy retain the full logged paths.

Detaching a Workspace reference changes draft state only; existing Workspace bytes remain available in Files. Cached composer removal follows the staging decision, which supersedes this note's immediate-upload and cache-retention choice. Each composer upload batch owns one AbortController; changing sessions or unmounting aborts that batch and prevents late results from attaching to another session. While a batch is pending, both keyboard and button submission wait for it to settle.

The package contracts live in [ui-conversation](../../../../packages/client/ui-conversation/README.md) and [ui-attachment](../../../../packages/client/ui-attachment/README.md).

## Alternatives considered

**Keep uploaded filenames as editable inline text.** This preserves existing reference editing but consumes draft space and makes attachment removal depend on text selection. Cards keep file selection independent of message editing.

**Replace canonical paths with shortened display names.** This can select the wrong file when basenames collide and changes the logged model input. Ellipsis belongs only to presentation.

**Create a separate attachment viewer.** This duplicates format handling, authorization, and panel lifecycle already owned by Workspace. Cards use the same session-scoped preview actions as sent references.

## Verification

Focused component and input tests cover mixed images and files, file-only admission, canonical serialization and copy, command refusal, failure retention, persistence, session isolation, detach without preview, and upload cancellation. The [assembled Web scenario](../../../../apps/web/tests/file-attachments.e2e.ts) checks responsive sent references, cached upload cards, HTML and extensionless-file previews, draft reload, and removal using the real Loader and viewer with a local staging endpoint stand-in.

## Consequences

Filenames cannot enlarge the composer or sent bubble, while the model and replay retain exact paths. Uploaded file references have durable draft state; native image ownership and lightbox behavior stay with their existing mechanisms. Cards appear after each completed upload and the composer exposes batch-level activity rather than per-file byte progress. Unsupported binary previews retain the Workspace viewer's existing download behavior.
