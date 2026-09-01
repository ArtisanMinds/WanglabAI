# Agent Note: WangH Workspace Projection and Lazy Capabilities

Status: implemented

English | [中文](2026-09-01-wangh-workspace-projection-and-lazy-capabilities.zh.md)

## Problem

The [Session Workspace and Terminal Surfaces](2026-08-22-session-workspace-terminal-surfaces.md) decision owns the browser layout, and [WangH Embedded Conversation Ownership](2026-08-24-wangh-embedded-conversation-ownership.md) owns the high-level OpenWebUI/DSH boundary. The integration uses one durable rule for projecting a selected Workspace and subspace into OpenWebUI's native sidebar folders, carrying one Workspace identity through Files and persistent Terminals across Agent Runs, keeping Skill bodies out of standing model context, and presenting authoritative cost without duplicate rows.

Without that rule, a Workspace-bound conversation can remain loose in the sidebar, a later Agent Run can inherit a Terminal credential tied to the first Run, every installed Skill or clock value can churn the request prefix, and the browser can display cost independently from the metrics it qualifies.

## Decision

A draft with no selected Workspace receives a private `.wangh/chats/<user-chat-hash>` execution root and remains outside a Workspace folder. A selected Workspace root resolves to `.projects/<projectId>` and owns an OpenWebUI root folder marked with that id. Native child folders beneath that root are selectable subspaces: the root keeps the same cwd while the chosen child becomes the future chat's `folder_id`. Selection remains on the New Chat Hero at `/`; only the first accepted prompt creates the OpenWebUI chat and assigns it to the selected folder. Matching uses the private project-id marker rather than a mutable name, and the Host returns the authoritative folder id so OpenWebUI refreshes and expands the matching sidebar folder after materialization.

The Host-derived workspace binding is the only cwd authority. Browser upload, drag-and-drop, directory creation, navigation, preview, model-facing file and Shell tools, and the bottom Terminal all resolve that binding. A terminal credential carries `persistent_terminal` only for the interactive PTY path; it can survive a new Agent Run when user, DSH session, and cwd are unchanged. Ordinary processes remain bound to one Run, and a session or cwd change cannot reuse the PTY credential.

The native Extensions menu obtains its inventory from `tool.list` and `skill.list`. Shell, file reading and search, the Skill loader, and user questions remain hidden core capabilities; Chat exposes installed Web and code groups, while Work adds installed jobs, subagent, workflow, and document entries. Built-in modes start with installed Skills disabled, and selection is logged and enforced through `tool.select` or `skill.select`. The standing model context contains only enabled, model-invocable Skill catalog names and descriptions; complete instructions are read only when the model calls `skill(name)` or a user explicitly invokes the corresponding slash entry. WangH does not mount or force a global `time-context`; `clientTimeZone` remains durable user-message metadata, and time guidance reaches the model only through a composition that deliberately registers the native DSH capability.

The assistant message reveals the current turn's authoritative `Cost` beside its time, duration, TTFT, and throughput metrics only on hover or keyboard focus. The conversation's authoritative cumulative amount shares the bottom turns, steps, LLM/tool duration, cache, and token line. Both values come from New API/DSH billing receipts; the browser neither estimates price nor rewrites model identity or usage.

## Alternatives considered

**Use the Workspace name as the sidebar-folder key.** Names are mutable and can collide with a folder created by the user. A private project-id marker gives the integration a stable identity without adopting unrelated folders.

**Let each surface submit its own cwd.** Browser state can be stale or forged, and independent resolution lets Files, tools, and Terminal drift into different directories. One server-derived binding keeps all execution surfaces coherent.

**Create a new PTY for every Agent Run.** Runs own provider credentials and billing attribution, but an interactive shell belongs to the durable session workspace. Recreating it discards shell state and multiplies processes without improving isolation.

**Inject every Skill body and the current time on every request.** Eager bodies spend context and destabilize prefix caches even when a Skill is irrelevant; a continuously changing clock invalidates an otherwise reusable prefix. Summary discovery plus explicit loading preserves DSH's progressive-disclosure contract.

**Render turn and conversation cost in a permanent second row.** This duplicates the metrics hierarchy and consumes transcript space. Contextual turn detail and one cumulative footer keep both amounts discoverable without competing with message content.

## Consequences

Selecting a Workspace before the first prompt determines both the execution root and the conversation's native OpenWebUI folder without leaving the Hero or creating a chat row. A child subspace changes only sidebar placement inside its Workspace root. The right Files panel, model tools, and bottom Terminal observe the same root, while a no-Workspace conversation retains an isolated private directory.

Persistent PTYs remain warm across ordinary Run turnover without widening process credentials. Skill routing remains visible to the model, but instruction bodies and optional time context enter history only when invoked, improving prompt stability and cache reuse.

Folder creation and first-prompt materialization add one Host-owned synchronization step. Billing can settle after generation, so the UI retains the last confirmed receipt and updates the existing metric surfaces when a newer authoritative value arrives.

## Testing

Workspace-folder tests pin marker-based root reuse, nested subspace selection, Hero residency, first-prompt assignment, and `selectedFolder` synchronization. Workspace and Terminal tests pin upload and preview against the bound root, persistent PTY reuse across Agent Runs, and rejection across Session or cwd changes. Capability tests pin native catalog filtering and selection, summary-only Skill context, invocation-time body loading, and absence of forced time context; conversation UI tests pin hover-only turn `Cost` and cumulative cost in the shared footer line.
