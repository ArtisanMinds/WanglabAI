---
description: "The right Sidebar's workspace file browser for the dsh web client: the files page and one workspace tree per pane beside docked and floating file previews, listed one level at a time over the wire."
kind: "package-reference"
---

# @deepseek-ai/dsh-client-ui-sidebar-files

English | [中文](README.zh.md)

## Summary


Browse a Session's workspace tree beside the files you preview. Each pane, docked or floating, keeps one tree that every file tab in it shows: switching, opening, or closing files keeps its width, expansion, and scroll, and the tree marks the current file. A preview's tree opens a file in place of that preview; the `files` page opens it in a new tab where the right Sidebar places it by default. The root and expanded directories refresh automatically from direct-entry watches; manual reload remains available. The `files` page is reached from the guide and claims no resource address.

## Table of Contents

- [What it registers](#what-it-registers)
- [The navigator](#the-navigator)
- [The tree](#the-tree)
- [Reusable tree Factory](#tree-factory)
- [Model Experience](#model-experience)
- [Known Limitations and Deferred Work](#known-limitations-and-deferred-work)
- [Dev Note](#dev-note)

-----

<a id="what-it-registers"></a>
## What it registers

The header’s file-actions menu and the tree’s context menu create files or folders even when the directory is empty. New files retain the upload metadata pipeline and use the established Executor exclusive writer, including while an older workspace is still running. Renaming initially selects the filename without its extension, or the full directory name. Header errors sit on one truncated line before Reload; the shared Tooltip shows the complete text without shifting the tools. Dragging highlights the destination folder and shows its name; dropping on blank space targets the workspace root.

Existing entries can be dragged into a folder or back to the workspace root. The entry menu also offers Move to, using the same loaded directory tree. Moves retain upload metadata and update folder bindings; folder uploads refresh the host folder catalog.

The `workspace.files` command shows the navigator drawn beside a docked tab's content in the focused pane and moves keyboard focus to its tree, keeping the tab; from the conversation it uses the current Session's active dock pane. Elsewhere — the files page itself, a tab without the navigator, a Session without a working directory, a floating tab — it opens or focuses the files page, whose tree always shows. A guide gives way to the files page, and repeated opens retain one files page per pane. Desktop defaults to Mod+P. The guide entry displays the effective shortcut; Windows and macOS Web use the [shortcut service’s platform defaults](../shortcuts/README.md); Linux Web leaves this command unbound by default.

- **The type** — `ctx.sidebarRightTabs.register(...)` with kind `files`, id `@deepseek-ai/dsh-client-ui-sidebar-files`, band `builtin`, no patterns, and one guide entry (order 10, its title and description from the `sidebarFiles` namespace, its glyph a yellow folder) that opens the type.
- **The body** — the keyed `sidebar.right.pane.tab` seat under that id: a header row under the strip, then the tree. Outside embedded mode, the shared [`PathLabel`](../ui-primitives/README.md#component-catalog) displays the root path with subdued directories and a primary final segment. A clipped path retains its trailing characters with a left-edge fade; hovering reveals the full path. The reload control and the Session-scoped `sidebar.right.tab.files.actions` list stay at its right, with the displayed root passed as `absolutePath`; [`ui-open-in-app`](../ui-open-in-app/README.md) contributes the workspace directory opener.
- **The chip title** — the keyed `sidebar.right.pane.tab.title` seat under that id: a shared 16px `IconFolderCloseRegular` glyph before the type's label, using the Workspace tree theme color.

The [registration](src/client/index.ts) assembles the page, navigator, toggle, and tree Factories over the shared [files face](src/client/face.ts) and [pane store](src/client/store.ts).

<a id="the-navigator"></a>
## The navigator

Render `sidebar.files.navigator` with `FileNavigatorInput`: `{ useTabInfo, page, onOpen }`. The required `onOpen: (address: string) => void` callback belongs to the containing plugin; the navigator builds the file address without choosing placement. `page` controls presentation only: `true` always fills the files page, while `false` follows the preview's pane preference and available width.

The navigator is drawn below the preview's header, which spans the pane, at the right of the row it shares with the body. Beside a preview, its pane's record decides whether it shows: a pane starts with it hidden, and the choice holds for every file tab of the pane until the toggle, Escape, the workspace command, or navigation to a covered preview changes it. A pane without a record of its own, such as a floating panel a tab was dragged out into, starts hidden at the default width. A click outside the tree does not hide it, and opening content in another pane does not hide it either. On the files page the tree fills the page below the header, docked or floating, without a separator, and always shows: the page draws no toggle and Escape leaves it. A file the page opens starts with the destination pane's own choice, hidden for a pane that has made none.

Its width is the pane's preference, 260px until the reader drags the separator on its left edge with the primary button or moves it with the arrow keys, Home (narrowest), or End (widest), clamped to the row: at least 180px when the row allows it, and at most the row's width less 336px where the navigator sits beside the body and less 120px where it floats. Beside a preview in a viewport at least 768px wide, the row's width, measured by the face, picks one of three layouts. From 560px on, the navigator is a raised panel beside the body, 8px inside the row's top, right, and bottom edges and 8px clear of the body, which narrows by the panel and its margins but keeps at least 320px. From 400px up to 560px, the same panel floats over the body's right part, so the body keeps its full width and the part the panel leaves uncovered stays scrollable and interactive; the panel covers the body's scrollbar and a renderer's sticky toolbar where they run beneath it. Both panels have rounded corners, the floating dock panel's surface and shadow in light mode, and the compact tree's dark background with a soft white shadow in dark mode. The 560px threshold depends on the row alone, so resizing the tree never moves it between the two layouts. In a row narrower than 400px, or a viewport narrower than 768px, where the right Sidebar presents its panel fullscreen, the navigator fills the row below the header without the separator, and navigation to that preview hides the tree so the file shows. While filled, the covered body is hidden from keyboard navigation, including embedded frames. If the body holds focus when the row or viewport enters this layout, including the tree's first drawing, focus moves into the tree without changing the pane's open choice. The browser may blur the hidden body before the new width is reported; that focus also moves into the tree unless the reader moves the keyboard or the pointer, or the window loses focus, before the report. Docked and floating panes follow the same rules; the floating pane's resize handle remains reachable with the tree open in every layout. Beside a preview, an unmodified Escape that reaches the page's document from the body or the tree in the row closes the navigator at any row width and moves keyboard focus to the toggle; a key pressed while an embedded frame's document holds focus does not bubble to the page's document, so it leaves the navigator open. Escape is heard on the document after the row's own handlers, so a handler in the row that prevents it keeps it.

The preview's `onOpen` passes [`replaceTab: true`](../ui-sidebar-right/README.md#ctxsidebarright); the files page passes `{ paneId: panel.id }` when docked and omits placement when floating. The right Sidebar owns replacement, default docked placement, and reveal. A replacement retains the pane's tree. When the tree holds keyboard focus and an open replaces or switches the tab in the same pane, the next drawing focuses the current file's row; revealing another pane leaves the initiating tree and its focus unchanged.

A new `tab.navigation.revision` closes only the destination preview's tree, and only when it covers the content row at the destination's current width. The rule applies to every navigation source, including an open from that floating preview's own tree. Hidden trees consume navigation too, so manually showing one does not replay an old close. Ordinary tab switches, floating or docking, and revision `0` restored by reload or undo do not close the tree. The files face retains consumption records for the tab lifetime; navigation subscriptions end on tab closure or plugin disposal. The page's always-visible tree is not closed by navigation.

The tree marks the row of the current file with `aria-current`. While the tree is drawn, a file not yet revealed in the pane has its ancestors expanded one listed level at a time and its row scrolled into view; a kept level that is being listed again, as when a hidden tree shows or a collapsed directory reopens, is waited for before a name missing from it ends the reveal; the pane remembers the file it revealed last, so a remount of the same tab changes neither expansion nor scroll. A directory the reader collapses during a reveal ends it, and the pane counts the file as revealed. A file outside the workspace root, or one of another Session, is not located; under a Windows drive or UNC root, containment ignores case and separator spelling, and under a POSIX root it is case-sensitive.

<a id="the-tree"></a>
## The tree

Embedded file trees display the bound folder name or a localized default workspace title instead of the private storage directory. Chats in the same folder browse its shared files. Moving the active chat refreshes Files without replacing its Session, input, or history.

Embedded WanglabAI adds account/chat-scoped uploads, nested directory creation, rename, trash, downloads and on-demand file comparisons through the existing BFF and Executor. Default conversation roots support uploads as well as bound folders; a missing or stale binding shows its localized refusal in the shared Menu. Switching the workspace cancels queued uploads; successful edits invalidate the directory cache. Manual comparisons are bounded browser records scoped by account and chat, never model context.

File rows show a compact date beside the filename, using the recorded upload time when available and the filesystem modification time otherwise. Hovering the date reveals the full localized record; missing times stay hidden. Both values travel with the existing directory listing. The filename remains the row's accessible name; the full time is its description.

File selection uses the shared Checkbox and compact Button controls. Desktop row controls appear on hover or visible keyboard focus; an active selection also keeps checkboxes visible. Mouse clicks and automatic menu focus restoration do not pin them open after the pointer leaves. Touch controls remain visible. A single fixed bar below the scrolling tree provides select-all, partial selection, count, reference, download, trash and clear actions. Download sits between reference and trash; a single selected file downloads in its original format, while multiple files or a folder download as ZIP. Ordinary clicks still open files or toggle folders; Ctrl/Cmd toggles and Shift selects visible ranges. Moving to trash is recoverable, so the row menu, the selection bar and the Delete or Backspace key act at once without a confirmation. A text field keeps its own Delete and Backspace. A batch acts on its captured targets once, excludes immutable shared entries, removes selected descendants with their parent and retains failures for retry. A toast reports the count and offers Undo, which restores each moved entry to its original path through the same entry route; permanent deletion stays in the project storage trash.

The header's file-changes action toggles between the tree and its history and comparison view. History, Compare files, and the right-aligned Back button share one row; returning restores the existing tree and scroll position. Records group equivalent absolute and relative paths, emphasize the filename, and use the host-confirmed current folder name and loaded directory titles in rows and diff headers. Unknown sources use a localized fallback without private storage prefixes or identifiers. Display labels never replace file addresses; Open current file uses the native preview and editor route.

Comparisons select current-folder files through the shared Menu. Selection, menu, and result labels are relative to that folder, omit its repeated name, and retain real subdirectories; reads use unchanged addresses. Long labels ellipsize in the middle to fit the available width, retaining their beginning and filename suffix including the extension. The shared Tooltip exposes the complete relative name on hover and keyboard focus, and accessible labels retain it. Loaded entries and their explicit original-path aliases establish membership; an unloaded history target is offered only under a confirmed current folder root or directory alias. The immutable Session cwd alone does not establish embedded folder membership. Renames update display labels while retaining the confirmed folder root; incomplete catalogs preserve the current binding's confirmed name and root until the binding changes. The form supports Enter submission, whitespace handling, and cancellation; changing a selection or leaving the view aborts its active request.

History distinguishes manual saves from successful direct and PTC model operations. The open view updates on relevant settled journal events and browser storage changes; it adds no journal or storage subscriptions while closed and does not scan history for streaming text. The existing reload button and reopening the view also read manual records; a save from another pane in the same document appears after either action. PTC history without retained diff metadata remains openable and reports its diff as unavailable, separately from recorded size or computation limits.

Manual saves retain three-line contextual hunks for small changes in large files: each serialized entry is limited to 64 KiB, the latest 20 entries to 256 KiB, and diff calculation to 2 million input characters, 256 line edits, and 25 ms. Comparisons use the editor's captured pre-save text and never reconstruct an older version from the current file.

The tree keeps the session's working directory from `useSessions().byId[sessionId].cwd` as its root. Filesystem roots such as `/` and Windows drive roots are valid. Every level has an absolute tree key; ordinary children join the parent and entry name by `/`, while shared entries resolve their explicit workspace-relative address from the unchanged root. Listings use `remote.workspaceFiles.list(sessionId, absolutePath)` on `@deepseek-ai/dsh-api-workspace-files`; the adapter preserves entry addresses, display names, original absolute paths, and truncation. Rows keep directories first; Name and Time use left-aligned column headers separated by a hairline, with the timestamp column aligned to its header. Hovering or keyboard-focusing a header previews its direction; the active direction stays visible. The headers switch the ordering and reverse its direction on a repeated click. Names use natural, case-insensitive order by default. Time starts newest first and uses the same upload-or-modification timestamp as the row; missing or invalid times stay last in either direction, with name ties. Each tab retains its choice across refresh, folder scope changes, and body remounts. Sorting and Shift selection share one cached projection of loaded levels and make no listing request. Empty directories retain the sort and upload controls; new entries use the selected ordering. Dotfiles are shown like any other entry.

After the foreground conversation opens successfully, its Files title prepares only the root's direct entries through the existing listing cache, including while the dock panel is collapsed. Preparation creates no watches and reads no descendants; switching the foreground or folder scope cancels its pending read. The body adopts the same tree bucket without resetting expansion or scroll, then opens its ordinary directory watches and validates the listing after watch readiness. An already started body keeps ownership of its reader.

| Entry type | Row |
|---|---|
| `directory` | Toggles; reopening lists again and restores still-present expanded descendants. Displayed entries remain cached while collapsed. |
| `file` | Opens `dsh-resource://file/session/<sessionId>/<encoded path relative to the root>`, built by `fileAddressFor` from `@deepseek-ai/dsh-util-workspace-path` from the entry's absolute path and the tree's root, as [the navigator](#the-navigator) describes. While no registered tab type can open that address, for example without `ui-sidebar-documentpreview`, the row is shown greyed and not clickable with a line saying so, and it becomes clickable as soon as a type that opens it registers. |
| `other` | Shown greyed and not clickable, so the directory is reported whole. |

File and folder rows expose a compact `@` action with its own glyph size, independent of the multi-selection toolbar. It captures the current Session input selection and sends a revision-guarded reference through the existing `slash/input-insert-reference` event; shared entries reference their original absolute path and keep their displayed name. Folder references retain their trailing slash and folder appearance. The multi-selection toolbar also offers `@`: each selected file or folder is inserted through the same scoped, revision-guarded action, capturing the new caret and revision after each successful edit. Successful items are deselected; insertion stops on refusal and keeps pending items selected. Management uses tree addresses while references preserve original absolute paths. Missing paths or unavailable inputs show a localized refusal.

A level cut by the endpoint's entry cap ends with a marker; an empty level says so; a level that failed shows one line per code — `workspace-file/not-found`, `outside-workspace`, `not-directory` — and the transport's own message otherwise. Reload reads the root and currently expanded levels concurrently, retaining displayed entries during reads. Each newly opened directory still waits for watch readiness before its first listing; a removed ancestor cancels pending descendant reads. The reload button shows the shared ongoing indicator and `aria-busy` during reads; failures also use the shared Toast. Collapsed levels are fetched again when they next open. A session without a working directory shows a single line instead of a tree.

State lives in the type's own store, bucketed by tab id: `root`, `levels` (loading / ready / failed per absolute path), `expanded`, `autoRefresh`, and `scrollTop`, which the body tracks locally while scrolling and commits once when it unmounts. Because the store outlives the body, switching to another sidebar tab and back remounts the tree with its levels intact and its scroll offset restored. The store instance ends with its Session binding when the reader leaves the Session, so the body also hands the tree it last drew to the face when it unmounts, which retains it per Session and tab until the tab closes; returning to the Session seeds the new store with that tree when the workspace root and embedded folder scope are unchanged, and replaces the earlier binding's directory watches. The owner's `signal` ends a bucket: on abort the tab is forgotten, and neither a listing that settles afterwards nor the unmount's offset commit writes anything.

Each open `DirectoryNode` owns its target watch while the tree is drawn; collapse closes that node and its hidden descendants. Expansion changes during ancestor restoration update the store and pending nodes, so restored descendants follow the latest expansion preferences. Automatic refresh defaults to enabled; its separate toggle is hidden while state, labels, styles, and toggle logic remain. Changes received during a directory read or its completion remain pending for another refresh.

File rows expose the shared [context menu](../ui-context-menu/README.md) without invoking ordinary click navigation. Directory rows and the root path use the `directory` target for native reveal and path copying without expanding the tree.

<a id="tree-factory"></a>
## Reusable tree Factory

To draw workspace listings, changed files, or local diffs, declare `const TREE_OPTIONS = { slots: { accessory: ModuleLevelComponent }, fallback: null }` at module scope, then call `renderFactorySlot('sidebar.files.tree', input, TREE_OPTIONS)`. Keep the options and its `slots` object stable; recreating the local selection makes the whole tree redraw on parent renders. The root-scoped Factory is available only while the files plugin is loaded; without it, `renderFactorySlot` renders the supplied `fallback`, or nothing when omitted. Import declarations and `FileTreeInput`, `TreeEntry`, `TreeEntryMeta`, `TreeEntryKind`, and `TreeDirectoryState` type-only from `@deepseek-ai/dsh-client-ui-sidebar-files/client`; no component value is exported.

`FileTreeInput` carries `root`, flat `entries`, `expanded`, `onToggle(entry, expanded)`, and `onOpen(entry)`. Optional `directories` supplies loading, localized failure, and truncation states by key; `current` and `currentRef` mark and expose the current file button. `canOpen(entry)` can refuse a file without disabling its accessory. `rowTriggerProps(entry, kind)` supplies context menu handlers for directory rows and openable file rows. The Factory owns loading, empty, truncated, and unavailable copy through the files locale; callers own data access, expansion, opening, ancestor reveal, and scrolling.

A `TreeEntry` is `{ path, name, meta?: { kind?, hidden?, size? } }`. Only `/` separates levels; the parent is the prefix before the last `/`, or `root` when there is none. Names remain caller-supplied; repeated paths keep the first entry. Root-key entries are ignored, including the empty root. Missing intermediate directories are added once, with explicit entries taking precedence. An omitted kind means directory when entries lie below that path, otherwise file. Hidden rows use subdued ink without filtering; size is not drawn. Only visible levels sort, directories first and then by natural case-insensitive name order; each level keeps its sorting cache until its names or directory kinds change.

The local `accessory` slot has root scope and owner props `{ entry: TreeEntry }`; its Component may also use the derived `FactoryLocalComponentPropsOf<'sidebar.files.tree', 'accessory'>` seats. It receives only `entry` and the Factory's own seats, not the caller's store or inject face. Supply a module-level Component to preserve its identity. Its content sits beside the main button, never inside its action or disabled scope. The default Component renders nothing. The accessory wrapper always exists in the DOM; CSS hides it without taking row space when the slot is absent or its Component returns empty content.

An embedded folder binding change retires the previous directory nodes and cached levels, then lists the new scope under the same tree root and Tab lifetime. Late responses from the old scope cannot restore its entries. Folder-catalog renames update the label without changing the scope; conversation-title changes keep shared directory keys and expanded descendants stable.

<a id="model-experience"></a>
## Model Experience

None, as this package draws a workspace file tree in the browser and registers nothing model-facing.

#### KV Cache effect

None; directory listings travel over the Remote and assemble no model request.

## Known Limitations and Deferred Work

<a id="known-limitations-and-deferred-work"></a>
- **Navigation.** No search, artifact filter or current-file highlight.
- **One root.** The tree exposes one Session-scoped view and cannot browse above it. Embedded shared entries remain limited to the account's current folder membership.
- **Watches outlive a released Session.** The face cannot observe a Session binding ending, so a tab's directory watches keep running after the reader leaves the Session until the reader returns or the tab closes; the retained tree, with its loaded listings, is held for the same period.

<a id="dev-note"></a>
### Dev Note

<details>
<summary>Working context for maintainers — click to expand</summary>

None.

The page refresh shortcut refreshes the files page's tree through its ordinary directory reader while the tree shows; on a preview it reloads the preview. The page's reload control displays the effective binding on hover and keyboard focus.

</details>

Embedded WanglabAI file operations keep the conversation URL captured for the tab lifetime. The file tree reuses the native renderer; uploads retain the existing two-transfer queue and byte progress, cancellation and failed-file retry. File and folder management use account-scoped BFF routes. Source edits are available only after the complete text has loaded and save to the original file through the Executor.
