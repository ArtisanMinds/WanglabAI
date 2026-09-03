# Agent Note: WangH Embedded Conversation Ownership

Status: implemented

English | [中文](2026-08-24-wangh-embedded-conversation-ownership.zh.md)

## Problem

WangH embeds the DSH Web client inside an OpenWebUI conversation. OpenWebUI owns authentication, administrator-managed model access, sidebar records, Workspaces, titles, and billing, while DSH owns the agent event log, capability composition, model selection, files, and Shell execution. Letting both applications create conversations, select Workspaces, generate titles, or maintain transcripts produces duplicate records, mismatched working directories, repeated runtime startup, and UI reloads during routine model or Workspace changes.

The deployment must support hundreds of registered users and ordinary concurrency above twenty without one resident DSH process or terminal per conversation. A user's model, workspace, mode, Skill, and billing choices still need deterministic session semantics and tenant isolation.

## Decision

WangH uses a shared hot DSH worker pool. Agent sessions remain tenant-scoped and route to a worker by stable affinity; a browser conversation does not own a resident DSH process. Terminals are separate, lazy execution resources with a per-user concurrency limit.

A new conversation begins with a browser-minted draft route id and no OpenWebUI chat row. Selecting a Workspace keeps the New Chat Hero and `/` URL; the first accepted prompt materializes exactly one OpenWebUI record and binds the existing DSH Session. Opening or changing the model selector, Workspace picker, file drawer, or Terminal does not create a sidebar conversation. OpenWebUI stores no duplicate message transcript; DSH's append-only Session log remains the conversation authority.

Before the first prompt, the composer exposes the Workspace choice. An unselected draft uses its private conversation directory; selecting a shared Workspace root adopts a blank DSH Session whose immutable cwd is that root. Native OpenWebUI child folders are selectable subspaces: they change sidebar placement inside the same root without changing cwd or creating another DSH Session. Changing roots retargets the resident browser document to a new Session on the same hot Worker. The first prompt locks the binding. File RPCs, model-facing filesystem and Shell tools, Skills, and the bottom Terminal all resolve the same cwd. Shared Workspaces reuse one PTY per user and root; private Workspaces use one PTY per user and conversation. A live PTY is reused, explicit close releases it, and a Workspace change never reuses a PTY from another cwd.

The public mode roster contains Chat and Work. Both keep Shell, file discovery and reading, image reading, the Skill loader, and context compaction as hidden core capabilities. The native Extensions menu reads each Session's actual `tool.list` and `skill.list` catalogs: Chat exposes Search, Fetch, and code groups, while Work additionally exposes background jobs, subagents, workflows, user questions, and installed document Skills. Every visible extension starts disabled. A selection is logged through `tool.select` or `skill.select` and enforced by the owning registry; an unavailable capability never appears as a synthetic option. A complete Skill body enters model context only when selected and invoked.

OpenWebUI's administrator-managed model catalog is the only model roster projected into the embedded client. Administrator tags define visible groups, and model metadata supplies the display name, description, modalities, and icon. Each exact user-model pair restores the user's last accepted reasoning effort; without one, DSH's adapter-owned `defaultEffort` applies. The initial embedded identity and a revisioned browser cache keep the current model and last good directory visible while the authoritative RPC refreshes.

OpenWebUI is the sole title authority for embedded top-level conversations. Its native task model, prompt template, and provider adapter generate a title, and a compare-and-set write replaces only a placeholder title; there is no prompt-copy or DSH refresh fallback. WangH disables the DSH first-prompt title plugin only in Worker images, rejects embedded `session.refreshTitle`, and projects the OpenWebUI title into the resident DSH document. The conversation footer reads authoritative billing receipts: the current-turn amount excludes title generation, while the cumulative conversation amount includes every settled charge. Pending receipts use bounded exponential polling.

Model-visible identity and dynamic policy context use the WangH product name. Durable context provenance retains exact producer ids for replay, while browser chrome projects the system-prompt producer as `WangH`.

## Alternatives considered

**Run one DSH process per user or conversation.** This makes process and watcher residency grow with active users instead of work, so ordinary concurrency exhausts memory and startup capacity. Shared workers keep sessions isolated without duplicating the runtime.

**Let OpenWebUI and DSH both persist message history.** Two transcripts require continual reconciliation and make title, tool, and retry ownership ambiguous. OpenWebUI keeps routing metadata and the sidebar row; DSH keeps the conversation log.

**Keep one terminal per conversation regardless of workspace.** Project conversations would repeatedly create equivalent shells, while reusing a private shell across unrelated directories would violate isolation. The workspace-derived scope provides reuse only where cwd identity is shared.

**Maintain a second WangH capability catalog.** A static browser list can expose tools or Skills absent from the selected DSH composition and drift as plugins change. The native Session catalogs are the only selectable inventory and their registries enforce every selection.

**Randomize a model's initial reasoning effort.** Random defaults make identical sessions behave differently and ignore adapter capability knowledge. The last accepted exact-model preference followed by `defaultEffort` is deterministic and model-aware.

## Consequences

Blank pages do not create chat rows, Workspace and model changes stay in one resident browser document, and warm model metadata avoids fallback-icon and empty-selector flashes after the first catalog load. Runtime residency follows the bounded Worker pool and lazy Terminals rather than the number of users or conversations.

Workspace and preset choices are intentionally strongest before work begins. Changing either after the first prompt requires a new conversation so that cwd, prompt history, and cache semantics remain coherent. Extension toggles operate only on the selected Session's installed catalog while the Agent is idle. PDF, presentation, and other specialized capabilities require an installed Skill; they do not become permanent prompt content merely because the application can offer them.

The shared worker is an availability and capacity dependency, so deployment health checks and worker affinity must remain operational. Authoritative title and billing results may settle after the assistant response; the UI keeps the last confirmed value and refreshes asynchronously instead of inventing one.
