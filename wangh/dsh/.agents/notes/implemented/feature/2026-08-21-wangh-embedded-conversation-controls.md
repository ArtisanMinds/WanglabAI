# Agent Note: WangH embedded conversation controls

Status: implemented

English | [中文](2026-08-21-wangh-embedded-conversation-controls.zh.md)

## Problem

WanglabHarness embeds the DSH Web conversation inside OpenWebUI, but the two products previously initialized and owned overlapping model, workspace, and terminal controls. The browser could briefly render OpenAI, WangH, and DSH fallback identities before the selected model arrived. The model selector could expose native DSH or database-discovered rows that an OpenWebUI administrator had not enabled, repeat one administrator tag for every model, and present a guessed reasoning level that the exact adapter did not support.

Workspace ownership was similarly split between an OpenWebUI project selector and DSH's conversation surface. A user could not tell whether an unselected project meant no filesystem, a global folder, or a conversation folder. Opening a project control as a modal also displaced the conversation instead of behaving like a work surface. Treating each chat as a Terminal context would multiply long-lived runtime state even though WangH already isolates users and can constrain every operation by a server-owned cwd.

## Decision

### Host-projected model directory

OpenWebUI's administrator-managed, enabled, access-controlled model roster is the complete visible set in an embedded WangH conversation. The Host synchronizes one opaque DSH route per visible model and projects only display name, description, model icon, input modalities, and the first administrator tag. The browser coalesces models with the same tag into one visible group and shows descriptions in a hover card rather than repeating them in the selection rows. Image capability uses an image mark, not an attachment affordance.

DSH remains authoritative for the exact model's reasoning effort ids, labels, order, descriptions, defaults, and validation. WangH stores the last explicit effort per user and OpenWebUI model id. A model's first selection chooses randomly among its DSH-declared efforts after excluding `off`, `none`, and `disabled` when an active effort exists; no synthetic `default` effort is created. A stored value that is no longer declared is discarded before selection.

The initial HTML contains the selected model identity, description, exact icon, and permission-filtered icon maps before the DSH client boots. Directory loads refresh those values after a real model switch. Catalog refresh and synchronization use short bounded caches with per-user/runtime request coalescing, so navigation does not repeat expensive provider discovery while still observing administrator changes promptly.

### Conversation-owned workspace

Every chat has a workspace even when no OpenWebUI project is selected. Its default root is a server-derived opaque path below `.wangh/chats`; selecting an owned project uses that project's shared `.projects/<project-id>` root. The right-side details drawer contains the current binding, filesystem explorer, and project-management link. A normal new chat clears inherited global project selection; an explicit project-page navigation remains a one-shot intent.

An empty browser route uses a short-lived DSH session id without inserting an OpenWebUI chat row. The first accepted prompt or the first successful Workspace or Terminal operation atomically inserts that row and binds the existing DSH session. Workspace opens the drawer immediately and performs an idempotent binding request in the background; Terminal waits for a valid PTY lease. After either request succeeds, the embedded frame posts a materialization event, and the parent accepts it only from the current same-origin frame before replacing the URL and refreshing the sidebar.

Only a chat with no Agent run may change its project. One database transaction updates the OpenWebUI chat, WangH Agent session, project context snapshot, and deterministic DSH session id. After the first message, the selector is locked. Browser RPCs cannot submit an arbitrary cwd or DSH workspace id: the proxy rewrites creation and file operations to the server-computed root.

### Lazy leased terminal

The header exposes separate workspace and terminal icon buttons. Opening Terminal mounts xterm in the same right-side drawer and only then requests a PTY. The server reuses the user's existing `default` runtime context, derives one deterministic PTY id from user and chat, deletes any stale instance, applies the chat-scoped cwd, and creates the replacement in that order.

The browser receives only a short-lived lease plus scoped WebSocket and close paths. Closing the drawer, disconnecting the socket, unmounting the component, replacing a lease, or missing the attachment timeout deletes the PTY. Invalid creation responses also delete the just-created PTY before returning an error. A project or chat therefore changes filesystem scope without creating another long-lived Terminal context.

### Relationship to existing decisions

This integration does not supersede the advisory [LLM catalog](../architecture/2026-07-15-llm-model-catalog-and-acp-selection.md), [Web session model selector](2026-07-24-web-session-model-selector.md), [per-model pi-ai reasoning declarations](2026-08-08-pi-ai-per-model-reasoning-declarations.md), [Workspace composer picker](2026-08-07-workspace-picker-composer-entry.md), or [persistent PTY](2026-07-16-persistent-pty-sessions.md) decisions. Those mechanisms remain the native DSH contracts. This note records the narrower OpenWebUI embedding policy and the server boundary that projects them into WanglabHarness.

## Alternatives considered

**Expose every database or native DSH model.** Rejected because discovery is not administrator authorization. It would reintroduce hidden, disabled, disconnected, or tenant-inaccessible models and make the OpenWebUI Models page misleading.

**Guess reasoning levels from model names or OpenWebUI metadata.** Rejected because Claude, GPT, Gemini, DeepSeek, and private compatible endpoints have different exact vocabularies. Only the selected DSH adapter can validate the wire value.

**Keep a global project selector or open workspace management as a modal.** Rejected because workspace is conversation execution context. A right drawer lets files and Terminal remain available beside the transcript, while an atomic empty-chat bind prevents mid-run directory changes.

**Create one persistent Terminal context per chat or project.** Rejected because user isolation already belongs to the WangH runtime context and filesystem isolation belongs to the scoped cwd. Per-chat contexts would increase containers, recovery state, and cleanup work without strengthening the path boundary.

**Start the PTY with every conversation.** Rejected because most chats never use an interactive terminal. Lazy leases remove idle shells and make close/disconnect a bounded cleanup event.

## Verification

Backend tests pin administrator-only model projection, first-tag metadata, exact effort preservation and per-user memory, deterministic workspace and terminal ids, draft materialization, atomic empty-chat binding, first-run locking, terminal cwd-before-create ordering, and cleanup after invalid creation responses. Client tests pin merged model groups, hover descriptions, image capability marks, Workspace and Terminal materialization notifications, workspace binding, terminal connection, and late-lease cleanup. Type checking, GUI tests, built Web replay, the OpenWebUI Svelte check, production builds, and an isolated candidate browser run cover the assembled surface.

## Consequences

The selected model identity is stable from the first embedded paint through replies, and the selector reflects the same model roster administrators manage elsewhere in OpenWebUI. Reasoning behavior follows exact DSH capabilities while retaining each user's last valid choice. An abandoned blank page leaves no sidebar chat row and its short-lived DSH session is reaped after the configured TTL. Every materialized conversation has a clear filesystem root, project selection is explicit and immutable once execution begins, and files plus Terminal live beside Chat and Trajectory. The shared runtime keeps one user context while deterministic, leased PTYs prevent an unbounded terminal population. Short catalog caches may delay a just-saved administrator change for at most their configured few seconds; a normal reopen or forced retry then observes it.
