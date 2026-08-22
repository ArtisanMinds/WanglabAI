# Agent Note: Session Workspace and Terminal Surfaces

Status: implemented

English | [中文](2026-08-22-session-workspace-terminal-surfaces.zh.md)

## Problem

The Web shell exposed Workspace and Terminal actions without preserving their different product semantics. Workspace needs persistent navigation and file preview beside a conversation. Terminal needs an interactive PTY below the conversation, enough horizontal space, and a lifecycle tied to its visible dock. Putting both in one details mode made one surface replace the other, kept terminal connections alive after close, and allowed narrow layout concessions to reduce an explicitly opened panel to an invisible zero-width column.

WangH also cannot expose host paths directly to a browser. Every directory, file, and terminal operation must remain bound to the authenticated DSH session and its server-derived project root.

## Decision

Workspace is a session-scoped right-side drawer. It lists directories, creates child folders, and previews bounded files through `host.listDirectory`, `host.createDirectory`, and `host.readFile`. The WangH gateway resolves the session binding, constrains all paths to the conversation workspace, and performs filesystem operations through that user's executor. Produced-file folder actions and file-path rows open this same drawer instead of invoking a native application on the server.

Terminal is an independent `shell.bottom` slot. Opening it lazily imports xterm, obtains one scoped PTY lease, and connects its WebSocket. Closing the dock unmounts the terminal, closes the socket, and sends an idempotent lease delete. Switching sessions also closes the dock. Workspace and Terminal can therefore stay visible together without replacing the transcript or each other.

The normal column solver remains authoritative while the center and details columns fit. If it concedes an explicitly opened details panel to zero, the panel becomes a bounded right overlay instead. This rule applies to embedded and standalone narrow shells, so an accepted open action is always visible.

## Alternatives considered

**Open server paths with the host operating system.** This is meaningless for remote users and crosses the browser-to-server trust boundary.

**Keep Terminal as another details mode.** This prevents simultaneous file and shell work, gives the PTY poor geometry, and makes resource release depend on unrelated details navigation.

**Create one DSH process per user.** Workspace and PTY isolation belongs to session capabilities and executors, not duplicated DSH processes. Shared hot workers can preserve model adapters and caches while user operations remain scoped by signed session identity.

## Consequences

The right drawer now answers the user question "what files are in this conversation workspace?" and the bottom dock answers "what shell is running in that workspace?". A new conversation remains unpersisted until its first accepted prompt; opening either surface may materialize only the server-side workspace resources needed for the draft and does not create a duplicate DSH worker.

The browser never chooses an executor, terminal id, lease, or unrestricted path. The gateway remains responsible for ownership and path checks. File previews are size bounded, directory listings are entry bounded, and closing the visible terminal deterministically releases the PTY.

## Testing

Client tests pin independent layout state, lazy terminal loading, socket and lease cleanup, session switching, path scoping, folder creation, file preview, and narrow overlay geometry. Browser tests pin real `host.listDirectory` and `host.readFile` requests from produced-file and read rows. Backend tests pin session ownership, workspace traversal rejection, terminal-backed directory and file RPCs, size limits, and structured failures.
