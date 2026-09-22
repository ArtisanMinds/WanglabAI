# @deepseek-ai/dsh-client-ui-layout

English | [中文](README.zh.md)

Shell plugin: three-column AppFrame plus the `ctx.layout` panel-geometry service; it registers into the runtime-owned `root` slot and declares `sidebar`, `conversation`, `details`, and `conversation.empty`. Dragging Details directly reflows the conversation. Standalone widths range from 320px to 1280px and follow the concession chain; embedded Details can fill the frame. A closed standalone sidebar retains a 56px control rail, while embedded mode removes the redundant sidebar track. The package also seats the theme presenter: it consumes resolved `ctx.theme` snapshots and projects them onto the document (`html { color-scheme }` for native UA chrome, `body[data-ds-dark-theme]` from the active color scheme, the theme's alias tokens as inline variables on body, and one owned `<meta name="theme-color">` whose content follows the computed body background). Measuring after palette and token application keeps the rendered background as the single color authority; disposing the presenter removes its metadata node with its other global writes.

AppFrame keeps the conversation mounted and renders the details column when open; a connected Session renders through `SessionProvider`. The transient layout store starts the sidebar at its default width and details closed, and it never reads or writes `localStorage`. Standalone Hero and other unselected states derive a zero rendered details width without changing that stored preference. Standalone AppFrame retains the last non-blank Session id across those states: the first Session remains closed, an explicit details action opens the contract default width, returning to the same Session restores its unchanged width, and selecting a different Session closes details before paint. Embedded AppFrame retains an explicitly opened panel and its preferred width across Session changes, including draft directory rebinding; the session-scoped contents follow the selected working directory. The conversation owner share is empty, while the sidebar owner share contains only `collapsed` and `width`; registrants obtain business data from standard hooks and actions from their own inject faces.

Embedded Details can expand to the complete frame width. Dragging reflows the conversation until its remaining width falls below 420px; Details then fills the frame and the conversation stays mounted but hidden. The Details owner share supplies expand/restore controls: restore leaves at least 420px for the same conversation, or closes Details when the frame cannot fit both minimum widths. The file tree and preview keep their independent internal splitter. Standalone DSH retains the original concession chain. Embedded directory ownership is documented in the [Workspace Files decision](../../../.agents/notes/implemented/architecture/2026-09-05-workspace-files-and-capability-defaults.md).

The `/client` exports are the plugin body (`apply`/`inject`), `LayoutController`, and the four owner-share interfaces. AppFrame, the panel store, and the concession solver remain package-internal.

During column and terminal resizing, AppFrame paints geometry through requestAnimationFrame and commits layout state once on pointer release. Its drag lifecycle shares the embedding's `data-sidebar-resizing` signal so conversation anchoring and message-rail measurements pause until release. Cleanup removes only a signal owned by this frame. The tree/preview splitter uses the same paint scheduling so pointer movement does not repeatedly publish conversation state.

## Model Experience

None, as the layout shell manages browser viewing state; nothing here reaches a model request.

#### KV Cache effect

None; this package neither assembles nor sends a provider request.

## Known Limitations and Deferred Work

- **Panel geometry is transient** — reload restores the sidebar default and details closed; standalone Session changes also close details and forget its dragged width. Embedded Session changes retain panel geometry. Unselected surfaces render details at zero width without modifying geometry.
- **Rendered widths can differ from preferences** — standalone concession can hide Details, while embedded expansion can hide the conversation. Both retain their mounted state; consumers read resolved geometry instead of treating the stored width as rendered truth.
- **No scroll anchoring during squeeze reflow** — layout changes may move the reader's viewport.
