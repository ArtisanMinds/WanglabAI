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

The model list positions its checked row before paint and confines scrolling to the menu. Reopening the selector reuses a fresh per-session directory, avoiding a catalog request competing with every model choice. Loads wait for an in-flight selection; failed selection transport restores the controls, and late directory responses cannot overwrite a newer selection. Unchanged catalog preferences retain their objects and skip browser-storage writes. The [selector reference](../../../../packages/client/ui-model-selection/README.md) owns cache timing and refresh behavior.

The Command launcher contains only actions whose primary UI is a command. It omits `model` and `permission` because the composer owns their dedicated controls, and it omits `feedback` because the embedding Host owns that action. The composer controls continue to call the same DSH model-selection and permission operations, so removing duplicate discovery rows does not create a second state path.

### Native image routes

WanglabAI routes authorized GPT Image models through the OpenAI generation or multipart edit API, Nano Banana through Gemini `generateContent`, and Grok through its image generation or JSON edit API. Model metadata selects the family while the connection retains the exact upstream model mapping. Image models default to image-only output with independently editable text and vision inputs. Image selection reuses the DSH menu for 1K/2K and aspect ratio, with one output image and no reasoning effort.

The Host validates and persists image options per Session and model, then snapshots them when admitting the prompt. The last accepted quality is also saved under the user's settings row lock; new chats and image model selections restore that quality with Auto ratio. A later menu change cannot alter an admitted request. Automatic GPT Image and Gemini ratios follow the last reference or use a square; Grok receives `auto`. Successful smaller images are accepted without another generation request. Published prices come from the existing upstream price snapshot, with no currency conversion. Permanent file storage and request-id-based billing retain their existing ownership.

The aggregate gateway can still ignore Grok resolution or aspect-ratio fields. The configured transport duplicates those fields into gateway extension data, but the UI makes no exact-pixel guarantee and does not retry a successful response. Validation covers provider payloads, rejected 4K, fixed image count, session option persistence, and one request/charge for smaller successful images. Live gateway behavior remains outside this correction.

### Conversation modes and Skill

The embedded product projects DSH's native `minimal` and `standard` compositions as Chat and Work. Chat offers a compact catalog for conversation, Web search and fetch, files, persistent Shell for code and commands, and compaction. Work offers the complete WangH Agent catalog, including planning, goals, background jobs, delegation, document work, and workflows. Both modes start with installed Skills and optional extensions disabled; native Shell, file reading, image reading, file search, Skill loading, and user interaction remain enabled without appearing as extension switches. Selecting another model changes only the session's model route and reasoning choice; it does not rebuild either composition.

The conversation capability control is named Skill and uses DSH's native Skill icon. It reads the native Skill and tool catalogs once when opened: installed Skills remain individual entries, while selectable Web, code, jobs, subagent, document, and workflow tools appear as grouped controls. Persistent Shell and the preset's base filesystem remain native capabilities rather than pretend Skills. Built-in Chat and Work selection lets DSH apply the closed extension defaults once; WangH does not repeat `tool.list` and `tool.select` after the preset switch. Custom modes alone overlay their saved Skill and tool choices.

A custom mode is a user-owned, user-named configuration based on Chat or Work, not a third shipped composition and not the Skill control. WangH stores each user's mode names, default, base, and selected Skill and tool ids in that user's settings. The mode roster projects only the current user's entries. Selecting one mounts its native base and reapplies its saved choices, while later successful choices update that mode. No custom-mode directory, per-mode process, or shared preset mutation is created.

### Conversation-owned workspace

Every chat has a workspace even when no OpenWebUI project is selected. Its default root is `.wangh/chats/<hash>`, where the server hashes the authenticated user id together with the chat id; selecting an owned project uses that project's shared `.projects/<project-id>` root. The right-side details drawer contains the current binding, filesystem explorer, and project-management link. When the embedded frame cannot fit DSH's center and details minimums side by side, an opened drawer overlays the conversation's right edge at its preferred width capped by the frame; standalone DSH retains its three-column concession behavior. A normal new chat clears inherited global project selection; an explicit project-page navigation remains a one-shot intent.

An empty browser route uses a short-lived DSH session id without inserting an OpenWebUI chat row. Only the first accepted prompt atomically inserts that row and binds the existing DSH session. Workspace and Terminal operate against the draft session's server-derived root without creating a sidebar record: Workspace opens the drawer immediately and performs an idempotent binding request in the background, while Terminal waits for a valid PTY lease. The embedded bootstrap reports prompt admission only after its JSON-RPC response contains `accepted: true`; the parent accepts that event only from the current same-origin frame before replacing the URL and refreshing the sidebar.

Only a chat with no Agent run may change its project. One database transaction updates the OpenWebUI chat, WangH Agent session, project context snapshot, and deterministic DSH session id. After the first message, the selector is locked. Browser RPCs cannot submit an arbitrary cwd or DSH workspace id: the proxy rewrites creation and file operations to the server-computed root.

The Files explorer accepts picker and drag-and-drop uploads through a chat-scoped same-origin route. WangH streams the multipart body through its existing Terminal workspace gateway with the current DSH session identity, accepts only the current root or a descendant as the destination, and refreshes the selected directory when the upload finishes. Workspace uploads do not insert composer references; conversation-region drops use the separate attachment workflow. The [embedded-state decision](../bug-fix/2026-09-12-embedded-conversation-state.md) governs folder selection, drop ownership, and deletion. Unbound conversations use their own `.wangh/chats/<hash>` directory and remain outside project metering; project-bound uploads continue through the existing storage ledger and quota.

Files quotes read the mounted composer's native selection only at insertion time. The binding belongs to one Session, uses the rendered draft revision to reject stale positions, and unregisters on editor teardown. Consecutive insertions retain their pending caret until the draft renders; stale restorations are discarded. Selection tracking does not publish input snapshots, poll the DOM, or scan draft text. This retains the existing textarea and undo transactions while matching DSH's selection-first insertion behavior.

### Lazy leased terminal

The header exposes separate workspace and terminal icon buttons. Workspace opens the right-side details drawer; Terminal opens a bottom dock and only then requests a PTY. The server reuses the user's existing `default` runtime context, derives a bounded PTY slot from the user and workspace, applies the active conversation's scoped cwd, and creates or reconnects that slot.

The browser receives only a scoped lease plus WebSocket and close paths. Collapsing the dock keeps its mounted xterm and PTY; closing a tab, eviction from the four-slot user bound, frame teardown, or an invalid creation response releases it. Returning to a still-cached workspace restores its tabs and scrollback without creating another DSH process or user executor.

### Native Web search relay

WangH keeps DSH's native `web_search` and `web_fetch` tools. The selected model adapter encodes their schemas in that model's native Chat Completions, Responses, Messages, or Gemini request. Hosted search resolves its model and protocol from the signed run credential and can make additional model requests through that run's relay. These requests have their own New API receipts but do not produce native assistant usage events. `web_fetch` uses DSH's HTTP fetch provider.

The signed run identity authorizes search against the current Agent run. Search and fetch return DSH tool results with bounded queries, response size, and deadlines; the normal model request continues through its administrator-authorized connection and native protocol unchanged. A shared DSH time-context projection refreshes once per minute, so every adapter receives the current date and timezone without rebuilding the system prompt for each model family.

### Authoritative conversation billing

New API consume records joined by provider request id are the only monetary source for WangH conversation billing. A relay persists one pending receipt when the provider response ends, then wakes the shared batch reconciler after New API's minimum commit delay; the periodic database scan remains the restart recovery path. No request creates its own lookup task, and provider-reported prices or token estimates never settle a charge.

The Host resolves the embedded DSH session to its OpenWebUI chat id and sums confirmed receipts across every Agent run owned by that user and chat, including runs stored under another DSH session. The latest run supplies the current-turn total; title and tag generation count only toward the conversation total. While a run or receipt remains pending, the response carries the confirmed current-turn and conversation sums, using zero only when no receipt has settled. A session-local browser store keeps each confirmed turn amount in the matching completed reply's Usage popover. The shared loader refreshes when cumulative token usage advances and bounds settlement polling even while generation continues.

The same response supplies complete token totals for visible completed turns. It deduplicates New API request ids, includes hosted-search receipts, and excludes native assistant mirrors and metadata requests. Stored consume logs take precedence over provisional row counters; cost-only history and unsettled receipts retain the native display. The client also retains native counts when a receipt does not cover their input or output totals. Unchanged turn summaries keep their store identity during another turn's settlement. Editing replaces the displayed suffix, while conversation charges retain all receipts. Token display does not change charging or add model calls and upstream queries.

Automatic titles use the configured OpenWebUI task model with a non-streaming JSON response format. Ordinary chat parameters cannot override that format or introduce stop strings that truncate the JSON. Text blocks can be joined for structured-title parsing; unstructured replies remain invalid. The Host conditionally replaces only placeholder titles and broadcasts the persisted value through the existing user-scoped emitter. Title attempts remain bounded and retain their confirmed receipts.

### Relationship to existing decisions

This integration does not supersede the advisory [LLM catalog](../architecture/2026-07-15-llm-model-catalog-and-acp-selection.md), [Web session model selector](2026-07-24-web-session-model-selector.md), [per-model pi-ai reasoning declarations](2026-08-08-pi-ai-per-model-reasoning-declarations.md), [Workspace composer picker](2026-08-07-workspace-picker-composer-entry.md), or [persistent PTY](2026-07-16-persistent-pty-sessions.md) decisions. Those mechanisms remain the native DSH contracts. This note records the narrower OpenWebUI embedding policy and the server boundary that projects them into WanglabHarness.

### Desktop interactions and file browsing

General settings save changes immediately through the existing serialized settings writer, with localized error feedback. Default mode and terminal permissions appear first using shared segmented controls. Full access confirmation describes commands and file access inside the user's isolated runtime, applies to new chats, and leaves existing chat permissions intact. Explanations remain on send-key behavior, conversation display, and tool details. Code blocks use translucent light/dark theme colors and an inset highlight. Only an active toolbar may blur its background, and sidebar resizing disables that effect to keep long transcripts responsive.

New users' selected and pinned models come independently from the administrator's defaults, filtered through the user's authorized catalog. Existing choices remain intact. Locating the current conversation fetches only owned sidebar metadata and displays the missing row without changing loaded-page counts, recency, pinning, or archive status. Folder ancestors open on demand, and ordinary pagination resumes with user scrolling rather than shifting the located row immediately.

The turn action row directly adapts the mirrored subproject desktop's shared ui-chat components, usage formatting, and dialog styles; usage folding accommodates the local durable chunk events. No feedback contributor is composed. Cost reads existing authoritative receipts, and timing includes root tool statistics. Compact mode folds completed process rows with expansion owned by viewing state.

Directory creation follows subproject target selection, breadcrumbs, empty states, IME handling, and asynchronous generation checks, adapted to OpenWebUI's Svelte folder API. Directory loading and folder uploads reuse DSH-better-sidebar level caching and browser entry collection. The change menu combines successful tool records with browser-local comparisons captured after manual saves. Those bounded comparisons use the existing user namespace and session identity, persist separately from composer drafts, and render through the shared Modal and DiffBlock. Failed saves and cancelled edits create no comparison; manual edits do not fabricate model tool events.

Direct CodeMirror editing keeps keystrokes out of conversation-store persistence and uses bounded, invalidation-aware preview caching. Save writes the current source; Cancel restores saved content without a request. VS Code syntax colors follow page theme tokens without recreating the editor. The production conversation bundle is minified while retaining the loader's single-module format. Large pasted text follows the owned attachment pipeline, with only a short excerpt and line count persisted; restoration reads the original through the authenticated content endpoint. Upload cards use OpenWebUI 0.5.10's loading-circle pattern and the existing attachment geometry. The queue publishes phase changes instead of byte samples, with cancellation tied to the original request signal. Abandoned OS drags clear their overlay on document exit or cancellation, with an idle expiry for iframe events the browser omits.

DOCX image bytes transfer separately from sanitized HTML, avoiding large base64 strings in the HTML parser. The browser conversion normalizes Mammoth's typed-array result to transferable ArrayBuffers. A real 10,312,809-byte document with 59 images passes conversion and browser image decoding. Preview layers accept 20 MiB. Recorded turn usage follows token-meter's omitted-zero cache convention whenever all prompt tokens are accounted for. Treating those zeros as missing would suppress an entire turn's cache hits after one uncached attempt. An explicit total with unattributed prompt tokens still leaves absent buckets unknown. This normalization applies during historical replay as well as live completion; monetary totals continue to use confirmed receipts.

OpenWebUI chat activity timestamps use seconds, while Agent run timestamps use milliseconds. Prompt admission converts at that boundary; sidebar normalization also tolerates records from the earlier millisecond regression. Calendar-based buckets and a shared visible-page clock update recency without per-row timers. Model information uses the same authorized directory and administrator modalities as model selection, together with published base prices.

The selective 0.1.5-rc.2 integration retains WangH's UI composition and file authorization. It adapts upstream ChatView's deferred scroll sampling and binary anchor lookup, Resources' shared operation lifetime, and file-upload's Blob Worker carrier. Mutable preview caches retain local revision invalidation instead of keeping a second stale copy in the runtime. Data Charts is an explicitly invoked bundled Skill; its offline HTML uses the same isolated workspace preview and server-backed downloads.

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

Backend tests pin administrator-only model projection, structured and legacy connection model resolution, first-tag metadata, exact effort preservation and per-user memory, deterministic workspace and terminal ids, prompt-only draft materialization, draft-safe utility access, atomic empty-chat binding, conversation-rooted multipart upload, first-run locking, terminal cwd-before-create ordering, cleanup after invalid creation responses, time-context composition, and provider-neutral search registration. Native relay tests pin Chat Completions, Responses, Anthropic Messages, and Gemini payload identity, including adapter-owned cache, reasoning, metadata, tool, and replay fields. Provider tests pin bounded MCP search and HTTP fetch results. Client tests pin parsed directory reuse, stale-effort replacement, merged model groups, hover descriptions, image capability marks, Workspace and Terminal access without a materialization event, workspace binding, picker and drag-and-drop upload, inserted file references, bottom-dock terminal connection, per-turn cost placement inside Usage, collapse persistence, and explicit tab release. Type checking, GUI tests, built Web replay, the OpenWebUI Svelte check, production builds, and an isolated candidate browser run cover the assembled surface.

Mode tests pin per-user roster and default isolation, Chat/Work base mapping, named custom-mode creation and removal, custom Skill and tool selection persistence and replay, both built-in modes starting without installed Skills or optional extensions, their different available catalogs, and mode switches clearing prior custom restrictions while retaining the hidden native core tools.

Billing tests pin first-turn zero display, confirmed values during settlement, multi-run and cross-session chat accumulation, metadata exclusion from the current turn, event-coalesced batch reconciliation, usage-driven client refresh, and bounded polling. Turn-node regressions cover mixed cached and uncached requests, retries without duplicate final usage, known zero buckets, and unattributed provider totals.

Title regressions cover JSON output independent of ordinary chat parameters, fragmented text reassembly, structured-result persistence, and title notification.

Focused selector checks cover initial and delayed positioning, keyboard entry, manual scrolling during refresh, fresh-directory reuse, pending selections, late responses, and retry after transport failure. The sidebar locator uses the folder-add button treatment with separate space for the Search shortcut hint.

## Consequences

The selected model identity is stable from the first embedded paint through replies, and the selector reflects the same model roster administrators manage elsewhere in OpenWebUI. Reasoning behavior follows exact DSH capabilities while retaining each user's last valid choice. An abandoned blank page leaves no sidebar chat row even when its Workspace or Terminal was opened, and its short-lived DSH session is reaped after the configured TTL. Every materialized conversation has a clear filesystem root, project selection is explicit and immutable once execution begins, and files plus Terminal live beside Chat and Trajectory. The shared runtime keeps one user context while four bounded, leased PTY slots prevent an unbounded terminal population. Web search and fetch produce DSH-native tool results without an auxiliary model turn. Catalog caches can delay visible administrator changes until refresh; model selection still validates current access on the server.

Chat remains useful for ordinary work without carrying Work's orchestration schemas, and Custom reuses those two mounted compositions instead of multiplying DSH processes. Optional schemas consume no model context until the user enables them; Work differs from Chat by offering the broader catalog, not by injecting it by default. A custom mode's saved Skill and tool ids can become invalid when an administrator removes a capability; DSH then rejects the selection explicitly rather than silently substituting another capability.

Users see each turn's confirmed cost in its Usage popover. A newly completed response can remain pending until New API publishes its consume record; confirmed amounts remain visible.
