# Agent Note: Session Workspace and Terminal Surfaces

Status: implemented

English | [中文](2026-08-22-session-workspace-terminal-surfaces.zh.md)

## Problem

The Web shell exposed Workspace, file, and Terminal actions without preserving their different product semantics. Workspace is a conversation execution-scope choice made before work starts. Files need persistent navigation and preview beside the conversation. Terminal needs interactive PTYs below the conversation, enough horizontal space, and lifecycles tied to visible tabs. Putting scope selection and both tools in one details mode made one surface replace another, allowed workspace binding after execution had started, kept terminal connections alive after close, and allowed narrow layout concessions to reduce an explicitly opened panel to an invisible zero-width column.

WangH also cannot expose host paths directly to a browser. Every directory, file, and terminal operation must remain bound to the authenticated DSH session and its server-derived project root.

## Decision

An empty conversation exposes one Workspace scope control beside the composer. It defaults to **No workspace**, which means no shared project is attached; WangH still derives a private `.wangh/chats/<hash>` execution root from the authenticated user and chat ids so files and commands remain fenced. The user may instead select one owned project before the first prompt. The first accepted prompt locks the scope, and a non-empty conversation never presents rebinding controls. Opening Files or Terminal does not change that scope.

Files is a mode of the session-scoped right details panel, reached from the header Tools menu or a produced-file action. It reads the Host-validated binding injected into the document and opens without a duplicate binding request, then lists directories, creates child folders, uploads browser files into the open folder, and previews bounded Workspace files through the Host bridge. A wide panel places the file tree on the left and the viewer/editor on the right; a compact panel stacks them. Its full-height handle resizes the panel from 320px to 1280px and directly reflows the mounted conversation, retaining 420px for chat whenever the frame can fit both. Markdown uses the native renderer, code and text use the editor surface, PDF and images use browser viewers, PPTX and DOCX converters load in the embedding WangH shell only when opened, and HTML uses a sandboxed preview with source inspection. UTF-8 text formats edit in place and save through the existing executor-backed write route; binary formats remain read-only. The first authoritative directory listing also supplies the file panel root while the asynchronous session `cwd` projection catches up, so folder creation and native browser file selection are available as soon as the listing is visible. The WangH gateway resolves the locked session scope, carries the current DSH session identity through upload and write requests, constrains all paths to its server-derived root, and performs filesystem operations through that user's executor. The Tools menu lists only surfaces with real registered behavior.

Terminal is an independent `shell.bottom` slot with a draggable height. Opening it lazily imports xterm and creates tab 0. At most four PTYs may be active in the user executor, identified by stable slots `0..3` within each workspace. Each tab obtains its own deterministic workspace-scoped PTY lease and connects one WebSocket. Inactive tabs and the collapsed dock remain mounted, preserving PTY state and scrollback. Switching sessions in the same workspace reuses its tabs; switching workspaces keeps recently used workspace tabs until the four-PTY limit requires eviction of the least recently used workspace. Closing a tab or evicting its workspace unmounts the panel and sends an idempotent lease delete. Files and Terminal can therefore stay visible together without replacing the transcript or each other.

The normal column solver remains authoritative while the center and details columns fit. If it concedes an explicitly opened details panel to zero, the panel becomes a bounded right overlay instead. This rule applies to embedded and standalone narrow shells, so an accepted open action is always visible.

The embedding host keeps one resident DSH document while the conversation surface stays mounted. A conversation change fetches the next Host-validated binding and sends it to that document, which rebinds its Session and reconnects the transport without rebuilding the plugin graph. A language change or explicit retry reloads the document. Late host model echoes do not reload or rebind it: after boot, DSH owns model selection and its catalog state. New Chat and ordinary model selection therefore preserve the plugin graph, model catalog cache, and Terminal-independent shell state while Session projections and Files state retarget to the selected conversation.

## Alternatives considered

**Open server paths with the host operating system.** This is meaningless for remote users and crosses the browser-to-server trust boundary.

**Keep Terminal as another details mode.** This prevents simultaneous file and shell work, gives the PTY poor geometry, and makes resource release depend on unrelated details navigation.

**Create one DSH process per user.** Workspace and PTY isolation belongs to session capabilities and executors, not duplicated DSH processes. Shared hot workers can preserve model adapters and caches while user operations remain scoped by signed session identity.

**Treat the private conversation directory as an always-selected Workspace.** This exposes an implementation root as a user project and makes an untouched draft appear bound. The UI calls it No workspace while WangH retains the private root as an execution and security mechanism.

## Consequences

The pre-prompt control answers "should this conversation share an existing project?", the right panel answers "what files can this conversation access?", and the bottom dock answers "which shells are running in that scope?". A new conversation remains unpersisted until its first accepted prompt; selecting a scope or opening either tool may materialize only the server-side draft resources and does not create an OpenWebUI Chat or a duplicate DSH worker.

The browser chooses only an owned project id and a bounded terminal slot. It never chooses an executor, terminal id, lease, or unrestricted path. The gateway remains responsible for ownership, path, lease, and concurrency checks. File previews are size bounded, directory listings are entry bounded, closing one terminal releases that PTY, and collapsing the dock retains its PTYs while the active-user executor remains lazily provisioned.

## Testing

Client tests pin pre-prompt-only scope selection, No workspace as the default, the real Tools menu, independent layout state, lazy terminal loading, four stable PTYs, dock collapsing, same-workspace session reuse, workspace LRU eviction, height dragging, socket and lease cleanup, path scoping, folder creation, upload availability before the `cwd` projection, upload-and-refresh behavior, tree/viewer ordering, text editing and save state, rendered Markdown, sandboxed HTML with source inspection, correlated DOCX conversion, file preview, and narrow overlay geometry. Browser tests pin an untouched draft remaining unpersisted, real folder creation and multipart upload, workspace listing and file reads, simultaneous Files and Terminal surfaces, PTY cwd, tab creation and cleanup, and iframe stability across model echoes. Backend tests pin session and project ownership, conversation-private root derivation, workspace traversal rejection, session-bound multipart upload, scoped executor-backed writes, terminal-backed directory and file RPCs, bounded slot identities, cross-worker leases, size limits, and structured failures.
