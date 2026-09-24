# Agent Note: Composer attachments are staged until Send

Status: implemented

English | [中文](2026-09-09-composer-attachment-staging.zh.md)

## Problem

Adding an attachment is a draft edit, not a request to change the selected project. Immediate Workspace uploads leave unwanted files behind when a user removes an attachment or abandons a prompt. Draft recovery still needs durable bytes, preview, and canonical file references after submission.

## Decision

WangH stores composer uploads in a user-owned cache through its existing file table. Upload and preview need no chat, native Session, or Executor. Draft metadata retains an opaque attachment identifier and filename. The homepage keeps its draft identifier per user and browser tab until admission, so reload restores the same draft. The existing file viewer reads an authenticated cache preview without directory navigation or editing; the original-byte download uses the same exact-owner authorization, including for administrators. Office rendering transfers cached bytes with their attachment identity and filename while retaining frame, session, workspace, and size validation.

The input admission transaction prepares attachments when the user sends. Preparation captures the current chat binding, copies each cached file through the existing Workspace upload and quota operation, and records its destination per chat and working directory. A retry reuses that destination. The native reference serializer receives the resulting Workspace path; failed preparation or prompt admission preserves the draft. Successful admission consumes only the attachments captured for that send.

Removing a staged card deletes only that user's marked cache entry. An already-open download finishes from its file descriptor; later preview or download requests receive Not Found. Workspace references and copies already produced by Send remain untouched. No automatic cache sweep, conversation cleanup, or migration is introduced. Direct Files-panel uploads retain their explicit Workspace behavior. This supersedes the immediate-upload and detach-retention portion of the [file-card decision](2026-09-08-composer-file-cards.md); its compact presentation, canonical reference, and input ownership rationale remain active.

The Files toolbar combines upload entry points in an Upload attachments menu. Its file and folder choices call the existing pickers and queue; relative folder paths, target capture, cancellation and admission remain shared. The menu changes no composer staging or Workspace access rules.

## Upload admission and progress

Composer and Workspace uploads cap each file at 512 MiB. The browser rejects oversized files before transport; the Host checks declared and actual bytes, multipart body bounds, temporary and destination disk capacity, and the existing Workspace quota. Disconnected multipart streams use the parser's failure cleanup; failed destination copies remove their temporary files. Request cancellation cannot undo a file that the server has already committed.

Cards expose the actual uploaded percentage and remain in the uploading state until the server responds. Composer progress cards share the horizontal attachment rail with completed attachments, while Workspace progress remains in the file explorer. Success removes the progress card immediately, letting the attachment rail or file tree represent the uploaded file without an intermediate processing stage. Integer percentage changes bound progress-driven React updates, while per-file cancellation and two concurrent transfers retain the existing queue. A progress circle describes transfer completion rather than claiming server persistence before its response.

## Long pasted text

The outer application owns the per-user conversion switch and character threshold through its existing settings service. Its authenticated parent-frame preference message updates the composer’s private observable, shared by blank and resident sessions. Conversion defaults to enabled above 1024 characters; disabling it preserves direct insertion at the selection. The validated threshold is an integer between 1 and 1,000,000. A preference change creates no new session or file request.

The attachment rail keeps the standard card height and does not render a floating excerpt preview. The second line shows the retained line count, then changes to Paste as text inside the card on hover or keyboard focus; coarse-pointer surfaces keep the action visible. Restoration alone fetches the owned bytes, inserts them at the current selection, and removes the staged attachment without converting the text again. The filename remains the full-file preview action, separate from restoration and removal.

## Alternatives considered

**Keep every composer upload in the project.** This conflates preparing a message with changing project files and makes removing an unsent attachment misleading.

**Keep bytes only in browser memory.** This loses an uploaded draft on reload and duplicates format preview handling. The existing file store and viewer provide durable staging with the same user identity.

**Create a separate attachment database or preview stack.** Neither is needed: file metadata can distinguish staging, and the existing Workspace viewer accepts the authenticated preview result.

## Consequences

Drafts can survive reload without polluting a Workspace. Send adds one copy operation before model admission; large batches therefore take time before the request starts. Cache retention consumes storage until explicit removal; automatic expiry requires a separate user-data retention decision. Cache access, removal, send retries, and failure retention are covered by focused route and input tests; the assembled viewer scenario covers preview and reload with cached bytes outside its workspace.
