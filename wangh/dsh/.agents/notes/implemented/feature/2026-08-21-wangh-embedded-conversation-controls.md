# Agent Note: WangH embedded conversation controls

Status: implemented

English | [中文](2026-08-21-wangh-embedded-conversation-controls.zh.md)

## Problem

WanglabHarness embeds the DSH Web conversation inside OpenWebUI, but the two products previously initialized and owned overlapping model, workspace, and terminal controls. The browser could briefly render OpenAI, WangH, and DSH fallback identities before the selected model arrived. The model selector could expose native DSH or database-discovered rows that an OpenWebUI administrator had not enabled, repeat one administrator tag for every model, and present a guessed reasoning level that the exact adapter did not support.

Workspace ownership was similarly split between an OpenWebUI project selector and DSH's conversation surface. A user could not tell whether an unselected project meant no filesystem, a global folder, or a conversation folder. Opening a project control as a modal also displaced the conversation instead of behaving like a work surface. Treating each chat as a Terminal context would multiply long-lived runtime state even though WangH already isolates users and can constrain every operation by a server-owned cwd.

Provider-hosted search responses differ across Chat Completions, Responses, Messages, and Gemini endpoints. Routing the DSH tool through those hosted response formats made search depend on the selected model protocol and caused valid model replies without the result block expected by another protocol.

## Decision

### Host-projected model directory

OpenWebUI's administrator-managed, enabled, access-controlled model roster is the complete visible set in an embedded WangH conversation. The Host synchronizes one opaque DSH route per visible model and projects only display name, description, model icon, input modalities, and the first administrator tag. The browser coalesces models with the same tag into one visible group and shows descriptions in a hover card rather than repeating them in the selection rows. Image capability uses an image mark, not an attachment affordance.

An OpenWebUI connection selects one native API and stores its models in an OpenCode-style `models` record keyed by the exact upstream model id; each value contains presentation metadata such as `name` and optional `family`. Reasoning effort never selects a second upstream id. The former `model_ids` semicolon list remains readable so existing connections route, while saving an edited connection writes only the structured record and the new-connection UI does not offer `mix_think`.

DSH remains authoritative for the exact model's reasoning effort ids, labels, order, descriptions, defaults, and validation. WangH stores the last accepted effort per user and OpenWebUI model id. Without a stored or profile default, the adapter selects the lowest active DSH-declared effort for that exact model; it does not infer from the model name or create a synthetic `default` effort. A stored value that is no longer declared is discarded before selection.

The initial HTML contains the selected model identity, description, exact icon, and permission-filtered icon maps before the DSH client boots. Directory loads refresh those values after a real model switch. The browser reuses one parsed administrator directory for every new-chat controller with the same catalog and client revisions, while catalog refresh and synchronization use short bounded caches with per-user/runtime request coalescing. Navigation therefore avoids repeated JSON parsing and provider discovery while still observing administrator changes promptly.

The Command launcher contains only actions whose primary UI is a command. It omits `model` and `permission` because the composer owns their dedicated controls, and it omits `feedback` because the embedding Host owns that action. The composer controls continue to call the same DSH model-selection and permission operations, so removing duplicate discovery rows does not create a second state path.

### Conversation modes and Skill

The embedded product projects DSH's native `minimal` and `standard` compositions as Chat and Work. Chat offers a compact catalog for conversation, Web search and fetch, files, persistent Shell for code and commands, and compaction. Work offers the complete WangH Agent catalog, including planning, goals, background jobs, delegation, document work, and workflows. Both modes start with installed Skills and optional extensions disabled; native Shell, file reading, image reading, file search, Skill loading, and user interaction remain enabled without appearing as extension switches. Selecting another model changes only the session's model route and reasoning choice; it does not rebuild either composition.

The conversation capability control is named Skill and uses DSH's native Skill icon. It reads the native Skill and tool catalogs once when opened: installed Skills remain individual entries, while selectable Web, code, jobs, subagent, document, and workflow tools appear as grouped controls. Persistent Shell and the preset's base filesystem remain native capabilities rather than pretend Skills. Built-in Chat and Work selection lets DSH apply the closed extension defaults once; WangH does not repeat `tool.list` and `tool.select` after the preset switch. Custom modes alone overlay their saved Skill and tool choices.

A custom mode is a user-owned, user-named configuration based on Chat or Work, not a third shipped composition and not the Skill control. WangH stores each user's mode names, default, base, and selected Skill and tool ids in that user's settings. The mode roster projects only the current user's entries. Selecting one mounts its native base and reapplies its saved choices, while later successful choices update that mode. No custom-mode directory, per-mode process, or shared preset mutation is created.

### Conversation-owned workspace

Every chat has a workspace even when no OpenWebUI project is selected. Its default root is `.wangh/chats/<hash>`, where the server hashes the authenticated user id together with the chat id; selecting an owned project uses that project's shared `.projects/<project-id>` root. The right-side details drawer contains the current binding, filesystem explorer, and project-management link. When the embedded frame cannot fit DSH's center and details minimums side by side, an opened drawer overlays the conversation's right edge at its preferred width capped by the frame; standalone DSH retains its three-column concession behavior. A normal new chat clears inherited global project selection; an explicit project-page navigation remains a one-shot intent.

An empty browser route uses a short-lived DSH session id without inserting an OpenWebUI chat row. Only the first accepted prompt atomically inserts that row and binds the existing DSH session. Workspace and Terminal operate against the draft session's server-derived root without creating a sidebar record: Workspace opens the drawer immediately and performs an idempotent binding request in the background, while Terminal waits for a valid PTY lease. The embedded bootstrap reports prompt admission only after its JSON-RPC response contains `accepted: true`; the parent accepts that event only from the current same-origin frame before replacing the URL and refreshing the sidebar.

Only a chat with no Agent run may change its project. One database transaction updates the OpenWebUI chat, WangH Agent session, project context snapshot, and deterministic DSH session id. After the first message, the selector is locked. Browser RPCs cannot submit an arbitrary cwd or DSH workspace id: the proxy rewrites creation and file operations to the server-computed root.

The Files explorer accepts picker and drag-and-drop uploads through a chat-scoped same-origin route. WangH streams the multipart body through its existing Terminal workspace gateway with the current DSH session identity, accepts only the current root or a descendant as the destination, and refreshes the selected directory when the upload finishes. The returned workspace-relative path is inserted into the current composer as a file reference, so the next model request can read the uploaded file without the user restating its location. Unbound conversations use their own `.wangh/chats/<hash>` directory and remain outside project metering; project-bound uploads continue through the existing storage ledger and quota.

### Lazy leased terminal

The header exposes separate workspace and terminal icon buttons. Workspace opens the right-side details drawer; Terminal opens a bottom dock and only then requests a PTY. The server reuses the user's existing `default` runtime context, derives a bounded PTY slot from the user and workspace, applies the active conversation's scoped cwd, and creates or reconnects that slot.

The browser receives only a scoped lease plus WebSocket and close paths. Collapsing the dock keeps its mounted xterm and PTY; closing a tab, eviction from the four-slot user bound, frame teardown, or an invalid creation response releases it. Returning to a still-cached workspace restores its tabs and scrollback without creating another DSH process or user executor.

### Native Web search relay

WangH keeps DSH's native `web_search` and `web_fetch` tools. The selected model adapter encodes their schemas in that model's native Chat Completions, Responses, Messages, or Gemini request, while execution remains provider-neutral: `web_search` calls the Wanglab MCP search provider and `web_fetch` calls DSH's HTTP fetch provider. Neither tool launches a second model request or parses one model family's hosted-search result as another family's result.

The signed run identity authorizes search against the current Agent run. Search and fetch return DSH tool results with bounded queries, response size, and deadlines; the normal model request continues through its administrator-authorized connection and native protocol unchanged. A shared DSH time-context projection refreshes once per minute, so every adapter receives the current date and timezone without rebuilding the system prompt for each model family.

### Authoritative conversation billing

New API consume records joined by provider request id are the only monetary source for WangH conversation billing. A relay persists one pending receipt when the provider response ends, then wakes the shared batch reconciler after New API's minimum commit delay; the periodic database scan remains the restart recovery path. No request creates its own lookup task, and provider-reported prices or token estimates never settle a charge.

The Host resolves the embedded DSH session to its OpenWebUI chat id and sums confirmed receipts across every Agent run owned by that user and chat, including runs stored under another DSH session. The latest run supplies the current-turn total; title and tag generation count only toward the conversation total. While a run or receipt remains pending, the response carries the confirmed current-turn and conversation sums, using zero only when no receipt has settled. A session-local browser store keeps each observed turn amount on its matching completed assistant footer as `Cost`, while the composer footer shows only the whole-conversation total. The shared loader refreshes when cumulative token usage advances and bounds settlement polling even while generation continues.

### Relationship to existing decisions

This integration does not supersede the advisory [LLM catalog](../architecture/2026-07-15-llm-model-catalog-and-acp-selection.md), [Web session model selector](2026-07-24-web-session-model-selector.md), [per-model pi-ai reasoning declarations](2026-08-08-pi-ai-per-model-reasoning-declarations.md), [Workspace composer picker](2026-08-07-workspace-picker-composer-entry.md), or [persistent PTY](2026-07-16-persistent-pty-sessions.md) decisions. Those mechanisms remain the native DSH contracts. This note records the narrower OpenWebUI embedding policy and the server boundary that projects them into WanglabHarness.

## Alternatives considered

**Expose every database or native DSH model.** Rejected because discovery is not administrator authorization. It would reintroduce hidden, disabled, disconnected, or tenant-inaccessible models and make the OpenWebUI Models page misleading.

**Guess reasoning levels from model names or OpenWebUI metadata.** Rejected because Claude, GPT, Gemini, DeepSeek, and private compatible endpoints have different exact vocabularies. Only the selected DSH adapter can validate the wire value.

**Label the capability control Custom or ship Custom as a third composition.** Rejected because Skill and tool selection changes capabilities within a conversation, while a custom mode is the named reusable result. Conflating them makes a model switch or capability toggle look like a runtime reconstruction and gives user configuration the wrong process-wide ownership.

**Keep a global project selector or open workspace management as a modal.** Rejected because workspace is conversation execution context. A right drawer lets files and Terminal remain available beside the transcript, while an atomic empty-chat bind prevents mid-run directory changes.

**Create one persistent Terminal context per chat or project.** Rejected because user isolation already belongs to the WangH runtime context and filesystem isolation belongs to the scoped cwd. Per-chat contexts would increase containers, recovery state, and cleanup work without strengthening the path boundary.

**Start the PTY with every conversation.** Rejected because most chats never use an interactive terminal. Lazy leases remove idle shells and make close/disconnect a bounded cleanup event.

**Use provider-hosted search for each model family.** Rejected because hosted-search result blocks vary by protocol and gateway, couple tool execution to the selected model, and may require an extra billable model request. The neutral DSH tool works with every native adapter.

**Extract URLs from the provider's answer text.** Rejected because prose is not a search result protocol. The Responses path requires both native-search completion and a schema-valid source document, so a normal model answer cannot make the DSH tool report success.

**Estimate cost from tokens or scope it to one DSH session.** Rejected because only New API knows the amount deducted from the upstream account, while one OpenWebUI conversation may span several Agent runs or DSH sessions. Either choice would show an unconfirmed price or reset the visible total during ordinary continuation.

## Verification

Backend tests pin administrator-only model projection, structured and legacy connection model resolution, first-tag metadata, exact effort preservation and per-user memory, deterministic workspace and terminal ids, prompt-only draft materialization, draft-safe utility access, atomic empty-chat binding, conversation-rooted multipart upload, first-run locking, terminal cwd-before-create ordering, cleanup after invalid creation responses, time-context composition, and provider-neutral search registration. Native relay tests pin Chat Completions, Responses, Anthropic Messages, and Gemini payload identity, including adapter-owned cache, reasoning, metadata, tool, and replay fields. Provider tests pin bounded MCP search and HTTP fetch results. Client tests pin parsed directory reuse, stale-effort replacement, merged model groups, hover descriptions, image capability marks, Workspace and Terminal access without a materialization event, workspace binding, picker and drag-and-drop upload, inserted file references, bottom-dock terminal connection, per-turn Cost placement, conversation-total placement, collapse persistence, and explicit tab release. Type checking, GUI tests, built Web replay, the OpenWebUI Svelte check, production builds, and an isolated candidate browser run cover the assembled surface.

Mode tests pin per-user roster and default isolation, Chat/Work base mapping, named custom-mode creation and removal, custom Skill and tool selection persistence and replay, both built-in modes starting without installed Skills or optional extensions, their different available catalogs, and mode switches clearing prior custom restrictions while retaining the hidden native core tools.

Billing tests pin first-turn zero display, confirmed values during settlement, multi-run and cross-session chat accumulation, metadata exclusion from the current turn, event-coalesced batch reconciliation, usage-driven client refresh, and bounded polling.

## Consequences

The selected model identity is stable from the first embedded paint through replies, and the selector reflects the same model roster administrators manage elsewhere in OpenWebUI. Reasoning behavior follows exact DSH capabilities while retaining each user's last valid choice. An abandoned blank page leaves no sidebar chat row even when its Workspace or Terminal was opened, and its short-lived DSH session is reaped after the configured TTL. Every materialized conversation has a clear filesystem root, project selection is explicit and immutable once execution begins, and files plus Terminal live beside Chat and Trajectory. The shared runtime keeps one user context while four bounded, leased PTY slots prevent an unbounded terminal population. Web search and fetch produce DSH-native tool results without an auxiliary model turn. Short catalog caches may delay a just-saved administrator change for at most their configured few seconds; a normal reopen or forced retry then observes it.

Chat remains useful for ordinary work without carrying Work's orchestration schemas, and Custom reuses those two mounted compositions instead of multiplying DSH processes. Optional schemas consume no model context until the user enables them; Work differs from Chat by offering the broader catalog, not by injecting it by default. A custom mode's saved Skill and tool ids can become invalid when an administrator removes a capability; DSH then rejects the selection explicitly rather than silently substituting another capability.

Users see each turn's confirmed amount beside that reply's runtime metrics and one cumulative amount below the composer, without converting provider telemetry into a bill. A newly completed provider response can remain marked as updating until New API publishes its consume record; the confirmed amount remains visible during that interval.
