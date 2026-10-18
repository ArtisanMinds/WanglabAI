---
description: "The right Sidebar's file-tree tab type for the dsh web client: the session workspace root listed one level at a time over the wire, opening files into the Sidebar by resource address."
kind: "package-reference"
---

# @deepseek-ai/dsh-client-ui-sidebar-files

English | [中文](README.zh.md)

## Summary

Browse a Session's workspace tree and open files in Sidebar previews. The root and expanded directories refresh automatically from direct-entry watches; manual reload remains available. The tab is reached from the guide and claims no resource address.

Embedded file trees display the bound folder name or a localized default workspace title instead of the private storage directory. Chats in the same folder browse its shared files. Moving the active chat refreshes Files without replacing its Session, input, or history.

## Table of Contents

- [What it registers](#what-it-registers)
- [The tree](#the-tree)
- [Model Experience](#model-experience)
- [Known Limitations and Deferred Work](#known-limitations-and-deferred-work)
- [Dev Note](#dev-note)

-----

<a id="what-it-registers"></a>
## What it registers

The `workspace.files` command opens or focuses the file page in the focused pane; from the conversation it uses the current Session's active dock pane. A guide gives way to the file page, and repeated opens retain one file page per pane. Desktop defaults to Mod+P. The guide entry displays the effective shortcut; Windows and macOS Web use the [shortcut service’s platform defaults](../shortcuts/README.md); Linux Web leaves this command unbound by default.

- **The type** — `ctx.sidebarRightTabs.register(...)` with kind `files`, id `@deepseek-ai/dsh-client-ui-sidebar-files`, band `builtin`, no patterns, and one guide entry (order 10, its title and description from the `sidebarFiles` namespace, its glyph a yellow folder) that opens the type.
- **The body** — the keyed `sidebar.right.pane.tab` seat under that id: a header row under the strip, then the tree. Outside embedded mode, the shared [`PathLabel`](../ui-primitives/README.md#component-catalog) displays the root path with subdued directories and a primary final segment. A clipped path retains its trailing characters with a left-edge fade; hovering reveals the full path. The reload control and the Session-scoped `sidebar.right.tab.files.actions` list stay at its right, with the displayed root passed as `absolutePath`; [`ui-open-in-app`](../ui-open-in-app/README.md) contributes the workspace directory opener.
- **The chip title** — the keyed `sidebar.right.pane.tab.title` seat under that id: a shared 16px `IconFolderCloseRegular` glyph before the type's label, using the Workspace tree theme color.

Source files under `src/client/`: `definition.tsx` (the type), `store.ts` (what it keeps), `face.ts` (Remote reads and watches), `directory-node.ts` (open directories and their lifetimes), `FilesBody.tsx` (what it draws, with its ordering and failure-line helpers), `FilesTitle.tsx` (the chip title), `locales.ts` (what it says), and `index.ts` (the wiring).

<a id="the-tree"></a>
## The tree

Embedded WanglabAI adds account/chat-scoped uploads, nested directory creation, rename, trash, downloads and on-demand file comparisons through the existing BFF and Executor. Default conversation roots support uploads as well as bound folders; a missing or stale binding shows its localized refusal in the shared Menu. Switching the workspace cancels queued uploads; successful edits invalidate the directory cache. Manual comparisons are bounded browser records scoped by account and chat, never model context.

The header's file-changes action toggles between the tree and its history and comparison view. History, Compare files, and the right-aligned Back button share one row; returning restores the existing tree and scroll position. Records group equivalent absolute and relative paths, emphasize the filename, and use the host-confirmed current folder name and loaded directory titles in rows and diff headers. Unknown sources use a localized fallback without private storage prefixes or identifiers. Display labels never replace file addresses; Open current file uses the native preview and editor route.

Comparisons select current-folder files through the shared Menu. Selection, menu, and result labels are relative to that folder, omit its repeated name, and retain real subdirectories; reads use unchanged addresses. Long labels ellipsize in the middle to fit the available width, retaining their beginning and filename suffix including the extension. The shared Tooltip exposes the complete relative name on hover and keyboard focus, and accessible labels retain it. Loaded entries and their explicit original-path aliases establish membership; an unloaded history target is offered only under a confirmed current folder root or directory alias. The immutable Session cwd alone does not establish embedded folder membership. Renames update display labels while retaining the confirmed folder root; incomplete catalogs preserve the current binding's confirmed name and root until the binding changes. The form supports Enter submission, whitespace handling, and cancellation; changing a selection or leaving the view aborts its active request.

History distinguishes manual saves from successful direct and PTC model operations. The open view updates on relevant settled journal events and browser storage changes; it adds no journal or storage subscriptions while closed and does not scan history for streaming text. The existing reload button and reopening the view also read manual records; a save from another pane in the same document appears after either action. PTC history without retained diff metadata remains openable and reports its diff as unavailable, separately from recorded size or computation limits.

Manual saves retain three-line contextual hunks for small changes in large files: each serialized entry is limited to 64 KiB, the latest 20 entries to 256 KiB, and diff calculation to 2 million input characters, 256 line edits, and 25 ms. Comparisons use the editor's captured pre-save text and never reconstruct an older version from the current file.

The tree keeps the session's working directory from `useSessions().byId[sessionId].cwd` as its root. Filesystem roots such as `/` and Windows drive roots are valid. Every level has an absolute tree key; ordinary children join the parent and entry name by `/`, while shared entries resolve their explicit workspace-relative address from the unchanged root. Listings use `remote.workspaceFiles.list(sessionId, absolutePath)` on `@deepseek-ai/dsh-api-workspace-files`; the adapter preserves entry addresses, display names, original absolute paths, and truncation. Rows are ordered directories first, then by natural, case-insensitive name; dotfiles are shown like any other entry.

After the foreground conversation opens successfully, its Files title prepares only the root's direct entries through the existing listing cache, including while the dock panel is collapsed. Preparation creates no watches and reads no descendants; switching the foreground or folder scope cancels its pending read. The body adopts the same tree bucket without resetting expansion or scroll, then opens its ordinary directory watches and validates the listing after watch readiness. An already started body keeps ownership of its reader.

| Entry type | Row |
|---|---|
| `directory` | Toggles; reopening lists again and restores still-present expanded descendants. Displayed entries remain cached while collapsed. |
| `file` | Opens `dsh-resource://file/session/<sessionId>/<encoded path relative to the root>`, built by `fileAddressFor` from `@deepseek-ai/dsh-util-workspace-path` from the entry's absolute path and the tree's root, through `useTabInfo().tab.actions.openResource`, landing in the tab's own pane. |
| `other` | Shown greyed and not clickable, so the directory is reported whole. |

File and folder rows expose an `@` action on hover or keyboard focus. It captures the current Session input selection and sends a revision-guarded reference through the existing `slash/input-insert-reference` event; shared entries reference their original absolute path and keep their displayed name. Folder references retain their trailing slash and folder appearance. Missing paths or unavailable inputs show a localized refusal.

A level cut by the endpoint's entry cap ends with a marker; an empty level says so; a level that failed shows one line per code — `workspace-file/not-found`, `outside-workspace`, `not-directory` — and the transport's own message otherwise. Reload reads the root and currently expanded levels concurrently, retaining displayed entries during reads. Each newly opened directory still waits for watch readiness before its first listing; a removed ancestor cancels pending descendant reads. The reload button shows the shared ongoing indicator and `aria-busy` during reads; failures also use the shared Toast. Collapsed levels are fetched again when they next open. A session without a working directory shows a single line instead of a tree.

State lives in the type's own store, bucketed by tab id: `root`, `levels` (loading / ready / failed per absolute path), `expanded`, `autoRefresh`, and `scrollTop`, which the body tracks locally while scrolling and commits once when it unmounts. Because the store outlives the body, switching to another sidebar tab and back remounts the tree with its levels intact and its scroll offset restored. The owner's `signal` ends a bucket: on abort the tab is forgotten, and neither a listing that settles afterwards nor the unmount's offset commit writes anything.

Each open `DirectoryNode` owns its target watch for the Tab lifetime; collapse closes that node and its hidden descendants. Expansion changes during ancestor restoration update the store and pending nodes, so restored descendants follow the latest expansion preferences. Automatic refresh defaults to enabled; its separate toggle is hidden while state, labels, styles, and toggle logic remain. Changes received during a directory read or its completion remain pending for another refresh.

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

<a id="dev-note"></a>
### Dev Note

<details>
<summary>Working context for maintainers — click to expand</summary>

None.

The page refresh shortcut refreshes the focused file tree through its ordinary directory reader. The reload control displays the effective binding on hover and keyboard focus.

</details>

Embedded WanglabAI file operations keep the conversation URL captured for the tab lifetime. The file tree reuses the native renderer; uploads retain the existing two-transfer queue and byte progress, cancellation and failed-file retry. File and folder management use account-scoped BFF routes. Source edits are available only after the complete text has loaded and save to the original file through the Executor.
