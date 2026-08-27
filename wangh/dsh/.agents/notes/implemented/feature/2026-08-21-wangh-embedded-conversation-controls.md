# Agent Note: WangH embedded conversation controls

Status: implemented

English | [中文](2026-08-21-wangh-embedded-conversation-controls.zh.md)

## Problem

WanglabHarness embeds the DSH Web conversation inside OpenWebUI, but the two products previously initialized and owned overlapping model, workspace, and terminal controls. The browser could briefly render OpenAI, WangH, and DSH fallback identities before the selected model arrived. The model selector could expose native DSH or database-discovered rows that an OpenWebUI administrator had not enabled, repeat one administrator tag for every model, and present a guessed reasoning level that the exact adapter did not support.

Workspace ownership was similarly split between an OpenWebUI project selector and DSH's conversation surface. A user could not tell whether an unselected project meant no filesystem, a global folder, or a conversation folder. Opening a project control as a modal also displaced the conversation instead of behaving like a work surface. Treating each chat as a Terminal context would multiply long-lived runtime state even though WangH already isolates users and can constrain every operation by a server-owned cwd.

WangH's configured New API gateway accepts native Web search through OpenAI Responses but does not preserve Anthropic `web_search_tool_result` blocks. Passing the DSH search provider's Messages request through unchanged therefore produced a successful auxiliary model response without citeable tool results, making the visible `web_search` tool fail after it had reached the provider.

## Decision

### Host-projected model directory

OpenWebUI's administrator-managed, enabled, access-controlled model roster is the complete visible set in an embedded WangH conversation. The Host synchronizes one opaque DSH route per visible model and projects only display name, description, model icon, input modalities, and the first administrator tag. The browser coalesces models with the same tag into one visible group and shows descriptions in a hover card rather than repeating them in the selection rows. Image capability uses an image mark, not an attachment affordance.

An OpenWebUI connection selects one native API and stores its models in an OpenCode-style `models` record keyed by the exact upstream model id; each value contains presentation metadata such as `name` and optional `family`. Reasoning effort never selects a second upstream id. The former `model_ids` semicolon list remains readable so existing connections route, while saving an edited connection writes only the structured record and the new-connection UI does not offer `mix_think`.

DSH remains authoritative for the exact model's reasoning effort ids, labels, order, descriptions, defaults, and validation. WangH stores the last explicit effort per user and OpenWebUI model id. A model's first selection chooses randomly among its DSH-declared efforts after excluding `off`, `none`, and `disabled` when an active effort exists; no synthetic `default` effort is created. A stored value that is no longer declared is discarded before selection.

The initial HTML contains the selected model identity, description, exact icon, and permission-filtered icon maps before the DSH client boots. Directory loads refresh those values after a real model switch. Catalog refresh and synchronization use short bounded caches with per-user/runtime request coalescing, so navigation does not repeat expensive provider discovery while still observing administrator changes promptly.

### Conversation modes and Skill

The embedded product projects DSH's native `minimal` and `standard` compositions as Chat and Work. Chat keeps the minimal workspace's conversation, Web search and fetch, files, persistent Shell for code and commands, optional Skills, and compaction; it omits planning, goals, background jobs, delegation, and workflows. Work carries the complete WangH Agent composition. Selecting another model changes only the session's model route and reasoning choice; it does not rebuild either composition.

The conversation capability control is named Skill and uses DSH's native Skill icon. It reads the current session's native `skill.list` and `tool.list` catalogs and commits choices through `skill.select` and `tool.select`; the host remains responsible for validation, durability, and execution restrictions.

A custom mode is a user-owned, user-named configuration based on Chat or Work, not a third shipped composition and not the Skill control. WangH stores each user's mode names, default, base, and selected Skill and tool ids in that user's settings. The mode roster projects only the current user's entries. Selecting one mounts its native base and reapplies its saved choices, while later successful choices update that mode. No custom-mode directory, per-mode process, or shared preset mutation is created.

### Conversation-owned workspace

Every chat has a workspace even when no OpenWebUI project is selected. Its default root is a server-derived opaque path below `.wangh/chats`; selecting an owned project uses that project's shared `.projects/<project-id>` root. The right-side details drawer contains the current binding, filesystem explorer, and project-management link. When the embedded frame cannot fit DSH's center and details minimums side by side, an opened drawer overlays the conversation's right edge at its preferred width capped by the frame; standalone DSH retains its three-column concession behavior. A normal new chat clears inherited global project selection; an explicit project-page navigation remains a one-shot intent.

An empty browser route uses a short-lived DSH session id without inserting an OpenWebUI chat row. Only the first accepted prompt atomically inserts that row and binds the existing DSH session. Workspace and Terminal operate against the draft session's server-derived root without creating a sidebar record: Workspace opens the drawer immediately and performs an idempotent binding request in the background, while Terminal waits for a valid PTY lease. The embedded bootstrap reports prompt admission only after its JSON-RPC response contains `accepted: true`; the parent accepts that event only from the current same-origin frame before replacing the URL and refreshing the sidebar.

Only a chat with no Agent run may change its project. One database transaction updates the OpenWebUI chat, WangH Agent session, project context snapshot, and deterministic DSH session id. After the first message, the selector is locked. Browser RPCs cannot submit an arbitrary cwd or DSH workspace id: the proxy rewrites creation and file operations to the server-computed root.

### Lazy leased terminal

The header exposes separate workspace and terminal icon buttons. Opening Terminal mounts xterm in the same right-side drawer and only then requests a PTY. The server reuses the user's existing `default` runtime context, derives one deterministic PTY id from the user, deletes any stale instance, applies the active conversation's scoped cwd, and creates the replacement in that order.

The browser receives only a short-lived lease plus scoped WebSocket and close paths. Closing the drawer, disconnecting the socket, unmounting the component, replacing a lease, or missing the attachment timeout deletes the PTY. Invalid creation responses also delete the just-created PTY before returning an error. A project or chat therefore changes filesystem scope without creating another long-lived Terminal context.

### Native Web search relay

WangH keeps DSH's native `web_search` tool and provider selection. Run setup configures the DeepSeek search provider for `openai-responses` and a run-scoped relay base. The provider sends one native Responses search request with a strict `web_search_results` JSON schema and accepts sources only when the response also contains a completed `web_search_call`. It reads provider-structured sources from top-level or message output, the completed call action, and URL citation annotations; validates HTTP(S) URLs; omits empty optional fields; deduplicates by URL; and never extracts URLs from ordinary prose.

The run-scoped Responses route authorizes the signed search identity against the current Agent run and resolves the configured search model through the same administrator-managed, access-controlled catalog. It maps only the provider model id, forwards the native Responses request to the selected New API connection, and records auxiliary usage and billing against that search model. Conversation Responses requests retain their existing run-protocol check.

### Authoritative conversation billing

New API consume records joined by provider request id are the only monetary source for WangH conversation billing. A relay persists one pending receipt when the provider response ends, then wakes the shared batch reconciler after New API's minimum commit delay; the periodic database scan remains the restart recovery path. No request creates its own lookup task, and provider-reported prices or token estimates never settle a charge.

The Host resolves the embedded DSH session to its OpenWebUI chat id and sums confirmed receipts across every Agent run owned by that user and chat, including runs stored under another DSH session. The latest run supplies the current-turn total; title and tag generation count only toward the conversation total. While a run or receipt remains pending, the response carries the confirmed current-turn and conversation sums, using zero only when no receipt has settled. The DSH footer loads this projection before the first step closes, refreshes when cumulative token usage advances, and bounds settlement polling even while generation continues.

### Relationship to existing decisions

This integration does not supersede the advisory [LLM catalog](../architecture/2026-07-15-llm-model-catalog-and-acp-selection.md), [Web session model selector](2026-07-24-web-session-model-selector.md), [per-model pi-ai reasoning declarations](2026-08-08-pi-ai-per-model-reasoning-declarations.md), [Workspace composer picker](2026-08-07-workspace-picker-composer-entry.md), or [persistent PTY](2026-07-16-persistent-pty-sessions.md) decisions. Those mechanisms remain the native DSH contracts. This note records the narrower OpenWebUI embedding policy and the server boundary that projects them into WanglabHarness.

## Alternatives considered

**Expose every database or native DSH model.** Rejected because discovery is not administrator authorization. It would reintroduce hidden, disabled, disconnected, or tenant-inaccessible models and make the OpenWebUI Models page misleading.

**Guess reasoning levels from model names or OpenWebUI metadata.** Rejected because Claude, GPT, Gemini, DeepSeek, and private compatible endpoints have different exact vocabularies. Only the selected DSH adapter can validate the wire value.

**Label the capability control Custom or ship Custom as a third composition.** Rejected because Skill and tool selection changes capabilities within a conversation, while a custom mode is the named reusable result. Conflating them makes a model switch or capability toggle look like a runtime reconstruction and gives user configuration the wrong process-wide ownership.

**Keep a global project selector or open workspace management as a modal.** Rejected because workspace is conversation execution context. A right drawer lets files and Terminal remain available beside the transcript, while an atomic empty-chat bind prevents mid-run directory changes.

**Create one persistent Terminal context per chat or project.** Rejected because user isolation already belongs to the WangH runtime context and filesystem isolation belongs to the scoped cwd. Per-chat contexts would increase containers, recovery state, and cleanup work without strengthening the path boundary.

**Start the PTY with every conversation.** Rejected because most chats never use an interactive terminal. Lazy leases remove idle shells and make close/disconnect a bounded cleanup event.

**Keep the Anthropic Messages search request.** Rejected because the configured gateway completes the model call without preserving `web_search_tool_result`; changing only the dated tool type yields ordinary `tool_use` blocks rather than server results.

**Extract URLs from the provider's answer text.** Rejected because prose is not a search result protocol. The Responses path requires both native-search completion and a schema-valid source document, so a normal model answer cannot make the DSH tool report success.

**Estimate cost from tokens or scope it to one DSH session.** Rejected because only New API knows the amount deducted from the upstream account, while one OpenWebUI conversation may span several Agent runs or DSH sessions. Either choice would show an unconfirmed price or reset the visible total during ordinary continuation.

## Verification

Backend tests pin administrator-only model projection, structured and legacy connection model resolution, first-tag metadata, exact effort preservation and per-user memory, deterministic workspace and terminal ids, prompt-only draft materialization, draft-safe utility access, atomic empty-chat binding, first-run locking, terminal cwd-before-create ordering, cleanup after invalid creation responses, and the run-scoped Responses search route. Native relay tests pin Chat Completions, Responses, Anthropic Messages, and Gemini payload identity, including adapter-owned cache, reasoning, metadata, tool, and replay fields. Provider tests pin completed-search proof, structured result and URL citation handling, URL filtering, request logging, and rejection of prose. Client tests pin merged model groups, hover descriptions, image capability marks, Workspace and Terminal access without a materialization event, nonzero embedded-drawer geometry, workspace binding, terminal connection, and lease lifetime through explicit close. Type checking, GUI tests, built Web replay, the OpenWebUI Svelte check, production builds, and an isolated candidate browser run cover the assembled surface.

Mode tests pin per-user roster and default isolation, Chat/Work base mapping, named custom-mode creation and removal, Skill and tool selection persistence and replay, and the native Chat catalog containing Shell, file editing, Web search, and Web fetch while excluding Work orchestration.

Billing tests pin first-turn zero display, confirmed values during settlement, multi-run and cross-session chat accumulation, metadata exclusion from the current turn, event-coalesced batch reconciliation, usage-driven client refresh, and bounded polling.

## Consequences

The selected model identity is stable from the first embedded paint through replies, and the selector reflects the same model roster administrators manage elsewhere in OpenWebUI. Reasoning behavior follows exact DSH capabilities while retaining each user's last valid choice. An abandoned blank page leaves no sidebar chat row even when its Workspace or Terminal was opened, and its short-lived DSH session is reaped after the configured TTL. Every materialized conversation has a clear filesystem root, project selection is explicit and immutable once execution begins, and files plus Terminal live beside Chat and Trajectory. The shared runtime keeps one user context while deterministic, leased PTYs prevent an unbounded terminal population. Web search again produces DSH-native tool results, at the cost of one schema-constrained auxiliary Responses model turn whose per-source provenance is weaker than a gateway that preserves native result blocks. Short catalog caches may delay a just-saved administrator change for at most their configured few seconds; a normal reopen or forced retry then observes it.

Chat remains useful for ordinary work without carrying Work's orchestration schemas, and Custom reuses those two mounted compositions instead of multiplying DSH processes. A custom mode's saved Skill and tool ids can become invalid when an administrator removes a capability; DSH then rejects the selection explicitly rather than silently substituting another capability.

Users see one continuously updated amount for the current turn and one cumulative amount for the conversation without converting provider telemetry into a bill. A newly completed provider response can remain marked as updating until New API publishes its consume record; the confirmed amount remains visible during that interval.
