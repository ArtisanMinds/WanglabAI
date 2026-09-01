# Agent Note: WangH Workspace Projection and Lazy Capabilities

Status: implemented

English | [中文](2026-09-01-wangh-workspace-projection-and-lazy-capabilities.zh.md)

## Problem

The [Session Workspace and Terminal Surfaces](2026-08-22-session-workspace-terminal-surfaces.md) decision owns the browser layout, and [WangH Embedded Conversation Ownership](2026-08-24-wangh-embedded-conversation-ownership.md) owns the high-level OpenWebUI/DSH boundary. The completed integration additionally needs one durable rule for projecting a selected project into OpenWebUI's native sidebar folders, carrying one workspace identity through Files and persistent terminals across Agent Runs, keeping Skill bodies out of standing model context, and presenting authoritative cost without duplicate rows.

Without that rule, a project-bound conversation can remain loose in the sidebar, a later Agent Run can inherit a terminal credential tied to the first Run, every installed Skill or clock value can churn the request prefix, and the browser can display cost independently from the metrics it qualifies.

## Decision

A draft with no selected project receives a private `.wangh/chats/<user-chat-hash>` execution root and remains outside a project folder. A selected project resolves to `.projects/<projectId>`. When the first accepted prompt materializes the draft, the Host resolves or creates a user-owned OpenWebUI folder marked with that project id and assigns the chat to it; matching uses the marker rather than a mutable folder name. A project binding takes precedence over a manual sidebar folder, while removing no project-created binding does not erase an unrelated manual folder. The Host returns the authoritative folder id so OpenWebUI refreshes and expands the matching sidebar folder and synchronizes `selectedFolder`.

The Host-derived workspace binding is the only cwd authority. Browser upload, drag-and-drop, directory creation, navigation, preview, model-facing file and Shell tools, and the bottom Terminal all resolve that binding. A terminal credential carries `persistent_terminal` only for the interactive PTY path; it can survive a new Agent Run when user, DSH session, and cwd are unchanged. Ordinary processes remain bound to one Run, and a session or cwd change cannot reuse the PTY credential.

The standing model context contains only the enabled, model-invocable Skill catalog entries needed for routing: each entry's name and description. The complete instructions are read only when the model calls `skill(name)` or a user explicitly invokes the corresponding slash entry. WangH does not mount or force a global `time-context`; `clientTimeZone` remains durable user-message metadata, and time guidance reaches the model only through a composition that deliberately registers the native DSH capability.

The assistant message reveals the current turn's authoritative `Cost` beside its time, duration, TTFT, and throughput metrics only on hover or keyboard focus. The conversation's authoritative cumulative amount shares the bottom turns, steps, LLM/tool duration, cache, and token line. Both values come from New API/DSH billing receipts; the browser neither estimates price nor rewrites model identity or usage.

## Alternatives considered

**Use the project name as the sidebar-folder key.** Names are mutable and can collide with a folder created by the user. A private project-id marker gives the integration a stable identity without adopting unrelated folders.

**Let each surface submit its own cwd.** Browser state can be stale or forged, and independent resolution lets Files, tools, and Terminal drift into different directories. One server-derived binding keeps all execution surfaces coherent.

**Create a new PTY for every Agent Run.** Runs own provider credentials and billing attribution, but an interactive shell belongs to the durable session workspace. Recreating it discards shell state and multiplies processes without improving isolation.

**Inject every Skill body and the current time on every request.** Eager bodies spend context and destabilize prefix caches even when a Skill is irrelevant; a continuously changing clock invalidates an otherwise reusable prefix. Summary discovery plus explicit loading preserves DSH's progressive-disclosure contract.

**Render turn and conversation cost in a permanent second row.** This duplicates the metrics hierarchy and consumes transcript space. Contextual turn detail and one cumulative footer keep both amounts discoverable without competing with message content.

## Consequences

Selecting a project before the first prompt now determines both the execution root and the conversation's native OpenWebUI folder. The right Files panel, model tools, and bottom Terminal observe the same root, while a no-project conversation retains an isolated private directory without pretending that it is a selected project.

Persistent PTYs remain warm across ordinary Run turnover without widening process credentials. Skill routing remains visible to the model, but instruction bodies and optional time context enter history only when invoked, improving prompt stability and cache reuse.

Folder creation and first-prompt materialization add one Host-owned synchronization step. Billing can settle after generation, so the UI retains the last confirmed receipt and updates the existing metric surfaces when a newer authoritative value arrives.

## Testing

Project-folder tests pin marker-based creation and reuse, first-prompt assignment, manual-folder preservation, `selectedFolder` synchronization, and draft project recovery. Workspace and Terminal tests pin upload and preview against the bound root, persistent PTY reuse across Agent Runs, and rejection across session or cwd changes. Skill tests pin summary-only catalog context, invocation-time body loading, and absence of forced time context; conversation UI tests pin hover-only turn `Cost` and cumulative cost in the shared footer line.
