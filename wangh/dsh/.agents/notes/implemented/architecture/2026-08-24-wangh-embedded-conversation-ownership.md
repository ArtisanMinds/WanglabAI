# Agent Note: WangH Embedded Conversation Ownership

Status: implemented

English | [中文](2026-08-24-wangh-embedded-conversation-ownership.zh.md)

## Problem

WangH embeds the DSH Web client inside an OpenWebUI conversation. OpenWebUI owns authentication, administrator-managed model access, sidebar records, projects, and billing, while DSH owns the agent event log, tool composition, model selection, files, and Shell execution. Letting both applications create conversations, select workspaces, or maintain transcripts produces duplicate records, mismatched working directories, repeated runtime startup, and UI reloads during routine model or project changes.

The deployment must support hundreds of registered users and ordinary concurrency above twenty without one resident DSH process or terminal per conversation. A user's model, workspace, mode, Skill, and billing choices still need deterministic session semantics and tenant isolation.

## Decision

WangH uses a shared hot DSH worker pool. Agent sessions remain tenant-scoped and route to a worker by stable affinity; a browser conversation does not own a resident DSH process. Terminals are separate, lazy execution resources with a per-user concurrency limit.

A new conversation begins with a browser-minted draft route id and no OpenWebUI chat row. The first accepted prompt materializes the OpenWebUI record and binds the existing DSH session. Opening the model selector, workspace picker, file drawer, or terminal does not create a sidebar conversation. OpenWebUI stores no duplicate message transcript; DSH's append-only session log remains the conversation authority.

Before the first prompt, the composer exposes the workspace choice. An unselected draft uses its private conversation directory; selecting a shared project adopts a blank DSH session whose immutable cwd is that project. The first prompt locks the binding. File RPCs, model-facing filesystem and Shell tools, Skills, and the bottom terminal all resolve the same cwd. Project workspaces reuse one PTY per user and project; private workspaces use one PTY per user and conversation. A live PTY is reused, explicit close releases it, and a workspace change never reuses a PTY from another cwd.

The public mode roster contains only Minimal and Work. Minimal retains file editing and search, persistent Shell, Web search, on-demand Skills, user questions, and context compaction; Work adds goals, planning, background jobs, delegation, and workflows. A session fixes its preset when work begins. Installed user-invocable Skills appear through the existing `/` picker and load only when selected or matched; deployment plugin settings remain the administrator-level configuration path. Individual model-facing tools do not hot-toggle inside established history because changing the tool schema and prompt composition would reduce prefix-cache reuse and make earlier calls inconsistent with later execution.

OpenWebUI's administrator-managed model catalog is the only model roster projected into the embedded client. Administrator tags define visible groups, and model metadata supplies the display name, description, modalities, and icon. Each exact user-model pair restores the user's last accepted reasoning effort; without one, DSH's adapter-owned `defaultEffort` applies. The initial embedded identity and a revisioned browser cache keep the current model and last good directory visible while the authoritative RPC refreshes.

DSH generates conversation titles. WangH accepts only a provider-generated non-empty title that differs from the user's original prompt and never writes a prompt-copy fallback. The conversation footer reads authoritative billing receipts: the current-turn amount excludes title generation, while the cumulative conversation amount includes every settled charge. Pending receipts use bounded exponential polling.

Model-visible identity and dynamic policy context use the WangH product name. Durable context provenance retains exact producer ids for replay, while browser chrome projects the system-prompt producer as `WangH`.

## Alternatives considered

**Run one DSH process per user or conversation.** This makes process and watcher residency grow with active users instead of work, so ordinary concurrency exhausts memory and startup capacity. Shared workers keep sessions isolated without duplicating the runtime.

**Let OpenWebUI and DSH both persist message history.** Two transcripts require continual reconciliation and make title, tool, and retry ownership ambiguous. OpenWebUI keeps routing metadata and the sidebar row; DSH keeps the conversation log.

**Keep one terminal per conversation regardless of workspace.** Project conversations would repeatedly create equivalent shells, while reusing a private shell across unrelated directories would violate isolation. The workspace-derived scope provides reuse only where cwd identity is shared.

**Expose arbitrary per-turn tool and Skill toggles.** Mid-history composition changes invalidate stable tool schemas and can leave logged calls with no executable definition. Presets define session composition, plugin settings define deployment availability, and Skills load on demand through the existing catalog.

**Randomize a model's initial reasoning effort.** Random defaults make identical sessions behave differently and ignore adapter capability knowledge. The last accepted exact-model preference followed by `defaultEffort` is deterministic and model-aware.

## Consequences

Blank pages no longer create chat rows, routine workspace changes stay in one browser document, and warm model metadata avoids fallback-icon and empty-selector flashes after the first catalog load. Runtime residency follows the bounded worker pool and lazy terminals rather than the number of users or conversations.

Workspace and preset choices are intentionally strongest before work begins. Changing either after the first prompt requires a new conversation so that cwd, tools, prompt history, and cache semantics remain coherent. PDF, presentation, and other specialized capabilities require an installed Skill; they do not become permanent prompt content merely because the application can offer them.

The shared worker is an availability and capacity dependency, so deployment health checks and worker affinity must remain operational. Authoritative title and billing results may settle after the assistant response; the UI keeps the last confirmed value and refreshes asynchronously instead of inventing one.
