/**
 * The file tree's body: the session's workspace root, listed one level at a time.
 *
 * Everything the tree keeps lives in its store, keyed by tab; everything it asks
 * for goes through its injected face. The component itself only decides what to
 * draw for each absolute path and what a click means: a directory toggles, a
 * file opens through the owner's `tabActions` for a `file:` viewer to claim, and
 * anything else is shown but refuses to open. The header uses the shared
 * PathLabel for the root, followed by reload and workspace directory actions.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { DragEvent, ReactNode } from 'react'
import clsx from 'clsx'
import type { RemoteFailure } from '@deepseek-ai/dsh-api-remotes/client'
import type {
  PropsLocale, PropsRenderFactories, PropsRenderSlots, PropsRuntime, PropsStore, TranslateNS, InjectFace,
} from '@deepseek-ai/dsh-client-ui-slots/client'
import {
  Checkbox, FileTypeIcon, IconFolderCloseRegular, IconFolderOpenRegular, IconRefreshOutlineRegular, Tooltip, Toast, classifyFileType,
  StateDot, IconEllipsisOutlineRegular, IconPauseOutlineRegular, IconPlayOutlineRegular, IconDiffOutlineRegular, PathLabel,
  Button, IconTrashOutlineRegular, IconCloseOutlineRegular, IconDownloadOutlineRegular,
  IconChevronUpOutlineRegular, IconChevronDownOutlineRegular, IconSearchOutlineRegular,
} from '@deepseek-ai/dsh-client-ui-primitives/client'
import { fileAddressFor, relativeDirectoryUnder, resolveWorkspacePath } from '@deepseek-ai/dsh-util-workspace-path'
import type { WorkspaceDirectoryEntry } from '@deepseek-ai/dsh-api-workspace-files/types'
import { entryPath } from './entry-path.ts'
import { failureLine, parentOf, treeRootOf } from './workspace-tree.ts'
import { orderEntries, entryTimestamp, nextFileTreeSort } from './file-tree-sort.ts'
import type { installWorkspaceLabels } from './workspace-labels.ts'
import type { FilesInjected } from './face.ts'
import type {} from './locales.ts'
import { locateFile, type FilesTreeState, type createFilesStore } from './store.ts'
import { FileChangesMenu } from './FileChangesMenu.tsx'
import type { FileChangesInjected } from './FileChangesMenu.tsx'
import { WorkspaceActions } from './WorkspaceActions.tsx'
import type { EntrySelection } from './WorkspaceActions.tsx'
import { trashWorkspaceEntries } from './workspace-batch.ts'
import type { WorkspaceTrashEntry } from './workspace-batch.ts'
import { WorkspaceUpdatingError } from './workspace-ops.ts'
import css from './FilesBody.module.css'

/** The body's composed props: the tab it draws, its store, its face, and its copy. */
export type FilesBodyProps =
  & PropsRuntime<'sidebar.right.pane.tab'>
  & PropsRenderSlots<'sidebar.right.tab.files.actions'>
  & PropsRenderFactories
  & PropsStore<ReturnType<typeof createFilesStore>>
  & InjectFace<FilesInjected>
  & FileChangesInjected
  & InjectFace<{ hooks: { workspaceLabels: ReturnType<typeof installWorkspaceLabels> } }>
  & PropsLocale<'sidebarFiles'>

/** Selection retains both the tree address for management and the original reference target. */
interface SelectableEntry extends WorkspaceTrashEntry {
  referencePath: string
}

/** What every level shares: the tab's tree and the two gestures. */
const WORKSPACE_DRAG_TYPE = 'application/x-wanglab-workspace-entries'

interface TreeContext {
  readonly orderedLevels: ReadonlyMap<string, readonly WorkspaceDirectoryEntry[]>
  readonly timeFormats: { full: Intl.DateTimeFormat; compact: Intl.DateTimeFormat }
  readonly onDragStart: (event: DragEvent, entry: SelectableEntry) => void
  readonly onReference: (path: string, directory: boolean, label: string) => void
  readonly onManage?: (selection: EntrySelection) => void
  readonly onSelect: (entry: SelectableEntry, mode: 'toggle' | 'range') => void
  readonly selection: ReadonlyMap<string, SelectableEntry>
  readonly selectionEnabled: boolean
  readonly selectionBusy: boolean
  readonly current: string | undefined
  readonly currentRef: (row: HTMLButtonElement | null) => void
  readonly dropTarget: string | undefined
  readonly state: FilesTreeState
  readonly onToggle: (parent: string, path: string) => void
  readonly onOpen: (path: string) => void
  readonly t: TranslateNS<'sidebarFiles'>
}

/** Flatten only currently expanded, successfully listed rows for Shift selection. */
function visibleSelectableEntries(state: FilesTreeState, orderedLevels: TreeContext['orderedLevels']): SelectableEntry[] {
  const rows: SelectableEntry[] = []
  const visit = (parent: string): void => {
    for (const entry of orderedLevels.get(parent) ?? []) {
      if (entry.type !== 'file' && entry.type !== 'directory') continue
      const path = entryPath(state.root, parent, entry)
      rows.push({ path, referencePath: entry.absolute_path ?? path, name: entry.name, shared: entry.shared === true, directory: entry.type === 'directory' })
      if (entry.type === 'directory' && state.expanded.includes(path)) visit(path)
    }
  }
  visit(state.root)
  return rows
}

/** One entry's row, and its children when it is an expanded directory. */
function Entry({ parent, entry, tree }: { parent: string; entry: WorkspaceDirectoryEntry; tree: TreeContext }): ReactNode {
  const path = entryPath(tree.state.root, parent, entry)
  const selectable: SelectableEntry = { path, referencePath: entry.absolute_path ?? path, name: entry.name, shared: entry.shared === true, directory: entry.type === 'directory' }
  const selected = tree.selection.has(path)
  const timestamp = entryTimestamp(entry)
  const date = timestamp === undefined ? undefined : new Date(timestamp * 1_000)
  const timeLabel = date === undefined ? undefined : tree.t(entry.uploaded_at === undefined ? 'file.modifiedAt' : 'file.uploadedAt', {
    time: tree.timeFormats.full.format(date),
  })
  const selection = tree.selectionEnabled ? <Checkbox className={css.selectEntry}
    hideLabel
    label={`${tree.t('file.select')}: ${entry.name}`} title={`${tree.t('file.select')}: ${entry.name}`} checked={selected}
    disabled={selectable.shared || tree.selectionBusy}
    onChange={() => { if (!selectable.shared) tree.onSelect(selectable, 'toggle') }} /> : null
  const reference = <Tooltip label={tree.t('file.reference')} side="top"><button type="button" className={clsx(css.entryTool, css.referenceTool)}
    aria-label={`${tree.t('file.reference')}: ${entry.name}`} onMouseDown={(event) => { event.preventDefault() }}
    onClick={() => { tree.onReference(entry.absolute_path ?? path, entry.type === 'directory', entry.name) }}><span className={css.referenceGlyph} aria-hidden="true">@</span></button></Tooltip>
  const manager = tree.onManage === undefined ? null : <Tooltip label={tree.t('file.actions')} side="top">
    <button type="button" className={css.entryTool} aria-label={`${tree.t('file.actions')}: ${entry.name}`}
      onClick={(event) => {
        event.currentTarget.focus({ preventScroll: true })
        const rect = event.currentTarget.getBoundingClientRect()
        tree.onManage?.({ path, name: entry.name, shared: entry.shared === true, directory: entry.type === 'directory', rect: {
          left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom, width: rect.width, height: rect.height,
        } })
      }}><IconEllipsisOutlineRegular /></button>
  </Tooltip>
  if (entry.type === 'directory') {
    const expanded = tree.state.expanded.includes(path)
    const current = tree.current === path
    return (
      <li className={clsx(css.item, selected && css.selectedItem)} data-files-entry="directory" data-files-path={path}
        data-files-name={entry.name} data-files-drop-target={tree.dropTarget === path || undefined}>
        {selection}
        <button type="button" className={css.row} ref={current ? tree.currentRef : undefined}
          aria-current={current || undefined} draggable={tree.selectionEnabled && !selectable.shared && !tree.selectionBusy}
          onDragStart={(event) => { tree.onDragStart(event, selectable) }} aria-expanded={expanded} onClick={(event) => {
          if (tree.selectionEnabled && !selectable.shared && (event.ctrlKey || event.metaKey)) { tree.onSelect(selectable, 'toggle'); return }
          if (tree.selectionEnabled && !selectable.shared && event.shiftKey) { tree.onSelect(selectable, 'range'); return }
          tree.onToggle(parent, path)
        }}>
          {expanded ? <IconFolderOpenRegular className={css.icon} /> : <IconFolderCloseRegular className={css.icon} />}
          <span className={css.name}>{entry.name}</span>
        </button>
        {reference}
        {manager}
        {expanded && <ul className={css.level}><Level path={path} tree={tree} /></ul>}
      </li>
    )
  }
  if (entry.type === 'file') {
    return (
      <li className={clsx(css.item, selected && css.selectedItem)} data-files-entry="file" data-files-path={path}>
        {selection}
        <button type="button" className={css.row} draggable={tree.selectionEnabled && !selectable.shared && !tree.selectionBusy}
          onDragStart={(event) => { tree.onDragStart(event, selectable) }} aria-label={entry.name} aria-description={timeLabel} onClick={(event) => {
          if (tree.selectionEnabled && !selectable.shared && (event.ctrlKey || event.metaKey)) { tree.onSelect(selectable, 'toggle'); return }
          if (tree.selectionEnabled && !selectable.shared && event.shiftKey) { tree.onSelect(selectable, 'range'); return }
          tree.onOpen(path)
        }}>
          <FileTypeIcon kind={classifyFileType(entry.name)} size={16} className={css.fileIcon} />
          <span className={css.details}>
            <span className={css.name}>{entry.name}</span>
          </span>
          {date !== undefined && timeLabel !== undefined && <Tooltip label={timeLabel} side="top" portal>
            <time className={css.fileTime} dateTime={date.toISOString()}>{tree.timeFormats.compact.format(date)}</time>
          </Tooltip>}
        </button>
        {reference}
        {manager}
      </li>
    )
  }
  return (
    <li className={css.item} data-files-entry="other" data-files-path={path}>
      <span className={clsx(css.row, css.other)} aria-disabled="true" title={tree.t('entry.other')}>
        <span className={css.name}>{entry.name}</span>
      </span>
    </li>
  )
}

/** One directory's rows: its state while listing, its entries once listed. */
function Level({ path, tree }: { path: string; tree: TreeContext }): ReactNode {
  const { state, t } = tree
  const level = state.levels[path]
  if (level === undefined || level.kind === 'loading') {
    return <li className={css.note} data-files-row="loading">{t('loading')}</li>
  }
  if (level.kind === 'failed') {
    return (
      <li role="alert" className={css.note} data-files-row="failed" data-files-code={level.failure.code}>
        {failureLine(t, level.failure)}
      </li>
    )
  }
  const entries = tree.orderedLevels.get(path) ?? []
  return (
    <>
      {level.failure !== undefined && <li role="alert" className={css.note} data-files-row="failed">{failureLine(t, level.failure)}</li>}
      {entries.length === 0 && <li className={css.note} data-files-row="empty">{t('empty')}</li>}
      {entries.map(entry => <Entry key={entryPath(state.root, path, entry)} parent={path} entry={entry} tree={tree} />)}
      {level.level.truncated && <li className={css.note} data-files-row="truncated">{t('truncated')}</li>}
    </>
  )
}

/** The file tree's body: the workspace root and whatever the reader has opened under it. */
export function FilesBody({
  useTabInfo, sessionId, useSessions, useStore, actions,
  attach, hold, bodyDrawn, currentDrawn, focus, placeBeside, reveal, scrolled, refresh, setAutoRefresh, toggle, t, renderSlot, renderFactorySlot, management, useWorkspaceLabels, useFileChanges, insertReference, inputActions,
}: FilesBodyProps): ReactNode {
  const timeLocale = t('file.timeLocale')
  const timeFormats = useMemo(() => ({
    full: new Intl.DateTimeFormat(timeLocale, { dateStyle: 'short', timeStyle: 'short' }),
    compact: new Intl.DateTimeFormat(timeLocale, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }),
  }), [timeLocale])
  const { tab, panel } = useTabInfo()
  const paneId = panel.id
  const searchBarOpen = useStore(store => store.byPane[paneId]?.searchBarOpen) === true
  const searchQuery = useStore(store => store.byPane[paneId]?.query) ?? ''
  const navigatorActive = searchBarOpen || searchQuery !== ''
  const bodyElement = useRef<HTMLDivElement | null>(null)
  const previousQuery = useRef(searchQuery)
  useEffect(() => {
    if (!navigatorActive && previousQuery.current !== '') bodyElement.current?.focus()
    previousQuery.current = searchQuery
  }, [navigatorActive, searchQuery])
  const openSearchResult = useCallback((address: string): void => {
    if (panel.isFloating) tab.actions.openResource(address)
    else tab.actions.openResource(address, { paneId: panel.id })
  }, [tab.actions, panel.id, panel.isFloating])
  const reportedFailures = useRef(new WeakSet<RemoteFailure>())
  const [failureToast, setFailureToast] = useState<{ text: string; sequence: number }>()
  const [referenceError, setReferenceError] = useState<string>()
  const [selectedEntry, setSelectedEntry] = useState<EntrySelection>()
  const [selectedEntries, setSelectedEntries] = useState<Map<string, SelectableEntry>>(() => new Map())
  const [trashing, setTrashing] = useState(false)
  const [downloading, setDownloading] = useState(false)
  const selectionBusy = trashing || downloading
  const [undoToast, setUndoToast] = useState<{ sequence: number; count: number; restore: { path: string; trashId: string }[] }>()
  const [batchError, setBatchError] = useState<string>()
  const selectionAnchor = useRef<string | undefined>(undefined)
  const batchAbort = useRef<AbortController | undefined>(undefined)
  const [changesOpen, setChangesOpen] = useState(false)
  const acceptDrop = useRef<((transfer: DataTransfer, directory?: string) => void) | undefined>(undefined)
  const bindDrop = useCallback((accept: ((transfer: DataTransfer, directory?: string) => void) | undefined) => { acceptDrop.current = accept }, [])
  const draggedEntries = useRef<readonly SelectableEntry[]>([])
  const dropRegion = useRef<HTMLDivElement>(null)
  const [dropTarget, setDropTarget] = useState<{ path: string; name: string }>()
  useEffect(() => {
    const reset = (): void => { setDropTarget(undefined) }
    const outside = (event: globalThis.DragEvent): void => {
      if (!(event.target instanceof Node) || !dropRegion.current?.contains(event.target)) reset()
    }
    const key = (event: KeyboardEvent): void => { if (event.key === 'Escape') reset() }
    window.addEventListener('dragover', outside, true)
    window.addEventListener('drop', reset, true)
    const end = (): void => { reset(); draggedEntries.current = [] }
    window.addEventListener('dragend', end)
    window.addEventListener('blur', reset)
    window.addEventListener('keydown', key)
    return () => {
      window.removeEventListener('dragover', outside, true)
      window.removeEventListener('drop', reset, true)
      window.removeEventListener('dragend', end)
      window.removeEventListener('blur', reset)
      window.removeEventListener('keydown', key)
    }
  }, [])
  useEffect(() => tab.actions.bindCommands({ refresh: () => {
    refresh(paneId)
    if (changesOpen) management?.listChanges?.()
  } }), [tab.actions, paneId, refresh, changesOpen, management])
  const { signal, actions: tabActions } = tab
  const workspaceLabels = useWorkspaceLabels(value => value)
  const workspaceLabel = workspaceLabels.bySession[sessionId]
  const scope = workspaceLabel?.scope
  const sessionCwd = useSessions(sessions => sessions.byId[sessionId]?.cwd)
  const cwd = sessionCwd ?? workspaceLabel?.root
  const state = useStore(store => store.byPane[paneId]?.tree)
  const target = tab.navigation.params?.path
  const revealPath = target === undefined || cwd === undefined ? undefined : resolveWorkspacePath(cwd, target)
  const current = useMemo(() => {
    if (state === undefined || revealPath === undefined) return undefined
    const path = relativeDirectoryUnder(state.root, revealPath)
    return path === undefined ? undefined : locateFile(state, path, 'any').current
  }, [state, revealPath])
  const currentRef = useCallback((row: HTMLButtonElement | null) => { currentDrawn(paneId, row) }, [currentDrawn, paneId])
  const currentSelection = useMemo(() => {
    if (state === undefined || selectedEntries.size === 0) return selectedEntries
    const retained = new Map(selectedEntries)
    for (const path of selectedEntries.keys()) {
      let child = path
      while (child !== treeRootOf(state.root)) {
        const parent = parentOf(state, child)
        const level = state.levels[parent]
        if (level?.kind === 'ready' && !level.refreshing && level.failure === undefined && !level.level.truncated
          && !level.level.entries.some(entry => entryPath(state.root, parent, entry) === child)) {
          retained.delete(path)
          break
        }
        if (parent === child || parent.length >= child.length) break
        child = treeRootOf(parent)
      }
    }
    return retained.size === selectedEntries.size ? selectedEntries : retained
  }, [state, selectedEntries])
  if (currentSelection !== selectedEntries) setSelectedEntries(currentSelection)
  const orderedLevels = useMemo(() => {
    if (state === undefined) return new Map<string, readonly WorkspaceDirectoryEntry[]>()
    return new Map(Object.entries(state.levels).flatMap(([path, level]) =>
      level.kind === 'ready' ? [[path, orderEntries(level.level.entries, state.sort)] as const] : []))
  }, [state?.levels, state?.sort])
  const visibleEntries = useMemo(() => state === undefined ? [] : visibleSelectableEntries(state, orderedLevels),
    [state?.root, state?.expanded, orderedLevels])
  const selectableEntries = useMemo(() => visibleEntries.filter(entry => !entry.shared), [visibleEntries])
  useEffect(() => {
    batchAbort.current?.abort()
    batchAbort.current = undefined
    selectionAnchor.current = undefined
    setSelectedEntries(new Map()); setUndoToast(undefined); setTrashing(false); setDownloading(false); setBatchError(undefined)
    setSelectedEntry(undefined); setChangesOpen(false); draggedEntries.current = []
  }, [tab.id, sessionId, scope, state?.root])
  useEffect(() => () => { batchAbort.current?.abort() }, [])
  useEffect(() => {
    const failures = Object.values(state?.levels ?? {}).flatMap(level => level.kind === 'loading' || level.failure === undefined ? [] : [level.failure])
    for (const failure of failures) {
      if (reportedFailures.current.has(failure)) continue
      reportedFailures.current.add(failure)
      setFailureToast(previous => ({ text: failureLine(t, failure), sequence: (previous?.sequence ?? 0) + 1 }))
    }
  }, [state?.levels, t])
  const bodyRef = useCallback((body: HTMLDivElement | null) => { bodyElement.current = body; bodyDrawn(paneId, tab.contentId, body) },
    [bodyDrawn, paneId, tab.contentId])
  useEffect(() => attach(paneId, tab.id, signal), [attach, paneId, tab.id, signal])
  useEffect(() => cwd === undefined ? undefined : placeBeside(tab.id), [cwd, placeBeside, tab.id])
  useEffect(() => cwd === undefined || signal.aborted ? undefined : hold(paneId, cwd, scope),
    [cwd, scope, paneId, signal, hold])
  useEffect(() => { reveal(paneId, tab.contentId, revealPath) }, [reveal, paneId, tab.contentId, revealPath])

  if (cwd === undefined) {
    return (
      <div className={css.status} data-files-state="no-workspace">
        <p className={css.statusLine}>{t('noWorkspace')}</p>
      </div>
    )
  }
  if (state === undefined) return null
  const referenceEntry = (path: string, directory: boolean, label: string): boolean => {
    const inserted = insertReference?.(path, directory, inputActions.captureInsertion(), label) === true
    setReferenceError(inserted ? undefined : t('file.referenceUnavailable'))
    return inserted
  }
  const tree: TreeContext = {
    orderedLevels,
    timeFormats,
    onDragStart: (event, entry) => {
      draggedEntries.current = selectedEntries.has(entry.path) ? [...selectedEntries.values()] : [entry]
      event.dataTransfer.setData(WORKSPACE_DRAG_TYPE, sessionId)
      event.dataTransfer.effectAllowed = 'move'
    },
    onReference: referenceEntry,
    ...(management === undefined ? {} : { onManage: setSelectedEntry }),
    selection: selectedEntries,
    selectionEnabled: management !== undefined,
    selectionBusy,
    current,
    currentRef,
    dropTarget: dropTarget?.path,
    onSelect: (entry, mode) => {
      if (entry.shared || management === undefined || selectionBusy) return
      setBatchError(undefined)
      setSelectedEntries((current) => {
        const next = new Map(current)
        if (mode === 'toggle') {
          if (next.has(entry.path)) next.delete(entry.path)
          else next.set(entry.path, entry)
        } else {
          const rows = visibleEntries
          const anchor = selectionAnchor.current
          const from = anchor === undefined ? -1 : rows.findIndex(row => row.path === anchor)
          const to = rows.findIndex(row => row.path === entry.path)
          if (from < 0 || to < 0) {
            if (next.has(entry.path)) next.delete(entry.path)
            else next.set(entry.path, entry)
            selectionAnchor.current = entry.path
          } else {
            for (const row of rows.slice(Math.min(from, to), Math.max(from, to) + 1)) if (!row.shared) next.set(row.path, row)
          }
        }
        if (mode === 'toggle') selectionAnchor.current = entry.path
        return next
      })
    },
    state,
    onToggle: (parent, path) => { toggle(paneId, parent, path, state.expanded) },
    // Every row is under the tree's root, so its address is session-relative.
    onOpen: (path) => { tabActions.openResource(fileAddressFor(sessionId, state.root, path)) },
    t,
  }
  const folderLabel = workspaceLabels.embedded && workspaceLabel?.root === state.root ? workspaceLabel.label ?? undefined : undefined
  const defaultRoot = workspaceLabels.embedded && folderLabel === undefined
  const rootLabel = !workspaceLabels.embedded ? state.root : folderLabel ?? t('workspace.default')
  const dropDestination = (event: DragEvent<HTMLDivElement>): { path: string; name: string } => {
    const row = event.target instanceof Element
      ? event.target.closest<HTMLElement>('[data-files-entry="directory"]')
      : null
    return row && event.currentTarget.contains(row)
      ? { path: row.dataset.filesPath!, name: row.dataset.filesName ?? rootLabel }
      : { path: state.root, name: rootLabel }
  }
  const dragFiles = (event: DragEvent<HTMLDivElement>): void => {
    if (event.dataTransfer.types.includes(WORKSPACE_DRAG_TYPE) && draggedEntries.current.length > 0) {
      event.preventDefault(); event.stopPropagation()
      const target = dropDestination(event)
      const valid = management !== undefined && !selectionBusy && !draggedEntries.current.some(entry => entry.path === target.path || target.path.startsWith(`${entry.path}/`))
      event.dataTransfer.dropEffect = valid ? 'move' : 'none'
      setDropTarget(valid ? target : undefined)
      return
    }
    if (!event.dataTransfer.types.includes('Files')) return
    event.preventDefault(); event.stopPropagation()
    event.dataTransfer.dropEffect = acceptDrop.current === undefined ? 'none' : 'copy'
    setDropTarget(acceptDrop.current === undefined ? undefined : dropDestination(event))
  }
  const refreshing = Object.values(state.levels).some(level => level.kind === 'loading' || level.kind === 'ready' && level.refreshing)
  const reload = (): void => {
    refresh(paneId)
    if (changesOpen) management?.listChanges?.()
  }
  const entries = [...selectedEntries.values()]
  const allVisibleSelected = selectableEntries.length > 0 && selectableEntries.every(entry => selectedEntries.has(entry.path))
  const batchSelection = entries.filter(entry => !entries.some(parent => parent.directory && parent.path !== entry.path && entry.path.startsWith(`${parent.path}/`)))
  const referenceSelected = (): void => {
    const inserted = new Set<string>()
    for (const entry of entries) {
      // Each synchronous edit advances the caret and revision. Capture again
      // through the existing row action instead of reusing a stale span.
      if (!referenceEntry(entry.referencePath, entry.directory, entry.name)) break
      inserted.add(entry.path)
    }
    if (inserted.size === 0) return
    selectionAnchor.current = undefined
    setSelectedEntries(current => new Map([...current].filter(([path]) => !inserted.has(path))))
  }
  // Moving to trash is recoverable, so it runs at once and offers undo instead of a confirmation.
  const trash = async (armed: readonly WorkspaceTrashEntry[]): Promise<void> => {
    if (!management || armed.length === 0 || batchAbort.current !== undefined) return
    const controller = new AbortController()
    batchAbort.current = controller
    setTrashing(true); setBatchError(undefined); setUndoToast(undefined)
    const results = await trashWorkspaceEntries(armed, management, controller.signal, 3)
    if (controller.signal.aborted) return
    batchAbort.current = undefined
    setTrashing(false)
    const restore = results.flatMap(result => result.ok && result.trashId !== undefined
      ? [{ path: result.entry.path, trashId: result.trashId }] : [])
    if (restore.length > 0) setUndoToast(previous => ({ sequence: (previous?.sequence ?? 0) + 1, count: restore.length, restore }))
    const failed = results.filter(result => !result.ok)
    const removed = new Set(results.filter(result => result.ok).map(result => result.entry.path))
    setSelectedEntries(current => new Map([...current].filter(([path]) => !removed.has(path)
      && !results.some(result => result.ok && result.entry.directory && path.startsWith(`${result.entry.path}/`)))))
    if (removed.size > 0) reload()
    if (failed.length > 0) setBatchError(t('file.batchTrashFailed', {
      failed: failed.length, total: armed.length,
      message: failed[0]?.error instanceof Error ? failed[0].error.message : t('file.failed'),
    }))
  }
  const download = async (entries: readonly WorkspaceTrashEntry[]): Promise<void> => {
    if (!management || entries.length === 0 || batchAbort.current !== undefined) return
    const controller = new AbortController()
    batchAbort.current = controller
    setDownloading(true); setBatchError(undefined)
    try { await management.downloadEntries(entries, controller.signal) }
    catch (error) {
      if (!controller.signal.aborted) setBatchError(t(error instanceof WorkspaceUpdatingError
        ? 'file.workspaceUpdating' : 'file.downloadFailed'))
    } finally {
      if (!controller.signal.aborted) { batchAbort.current = undefined; setDownloading(false) }
    }
  }
  const move = async (armed: readonly SelectableEntry[], destination: string): Promise<void> => {
    if (!management || selectionBusy || batchAbort.current !== undefined) return
    const controller = new AbortController(); batchAbort.current = controller
    setTrashing(true); setBatchError(undefined)
    const entries = armed.filter(entry => !armed.some(parent => parent.directory && entry.path.startsWith(`${parent.path}/`)))
    const moved = new Set<string>()
    try {
      for (const entry of entries) {
        await management.change(entry.path, 'move', destination, controller.signal)
        controller.signal.throwIfAborted(); moved.add(entry.path)
      }
    } catch (error) { if (!controller.signal.aborted) setBatchError(error instanceof Error ? error.message : t('file.failed')) }
    finally {
      if (!controller.signal.aborted) {
        batchAbort.current = undefined; setTrashing(false)
        setSelectedEntries(current => new Map([...current].filter(([path]) => !entries.some(entry => moved.has(entry.path) && (path === entry.path || path.startsWith(`${entry.path}/`))))))
        reload()
      }
    }
  }
  const undoTrash = async (restore: readonly { path: string; trashId: string }[]): Promise<void> => {
    if (!management) return
    setUndoToast(undefined)
    const controller = new AbortController()
    const failed = (await Promise.allSettled(restore.map(({ path, trashId }) => management.restore(path, trashId, controller.signal))))
      .filter(result => result.status === 'rejected')
    reload()
    if (failed.length > 0) setBatchError(t('file.undoTrashFailed', {
      failed: failed.length, total: restore.length,
      message: failed[0]?.reason instanceof Error ? failed[0].reason.message : t('file.failed'),
    }))
  }
  return (
    <div ref={dropRegion} className={css.root} data-files-state="tree" data-files-root={state.root}
      data-files-drop-active={dropTarget !== undefined || undefined}
      data-files-selecting={selectedEntries.size > 0 || undefined}
      onKeyDown={(event) => {
        // Delete (and Backspace on macOS) acts on the checked rows, never on text being edited.
        if ((event.key !== 'Delete' && event.key !== 'Backspace') || batchSelection.length === 0 || selectionBusy
          || event.target instanceof HTMLInputElement && event.target.type !== 'checkbox' || event.target instanceof HTMLTextAreaElement) return
        event.preventDefault()
        void trash(batchSelection)
      }}
      onDragEnter={dragFiles}
      onDragOver={dragFiles}
      onDragLeave={(event) => {
        if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setDropTarget(undefined)
      }}
      onDrop={(event) => {
        if (event.dataTransfer.types.includes(WORKSPACE_DRAG_TYPE)) {
          event.preventDefault(); event.stopPropagation(); setDropTarget(undefined)
          const entries = draggedEntries.current; draggedEntries.current = []
          if (entries.length) void move(entries, dropDestination(event).path)
          return
        }
        if (!event.dataTransfer.types.includes('Files')) return
        event.preventDefault(); event.stopPropagation(); setDropTarget(undefined)
        acceptDrop.current?.(event.dataTransfer, dropDestination(event).path)
      }}>
      {dropTarget !== undefined && <div className={css.dropHint} role="status">{t(draggedEntries.current.length > 0 ? 'file.moveDrop' : 'file.dropHere', { name: dropTarget.name })}</div>}
      <div className={css.header}>
        {defaultRoot
          ? <Tooltip label={t('workspace.default.hint')} side="bottom">
            <span className={clsx(css.path, css.defaultRoot)} tabIndex={0} data-files-path>{rootLabel}</span>
          </Tooltip>
          : <PathLabel path={rootLabel} className={css.path} data-files-path />}
        <span hidden>
          <button type="button" className={css.tool} aria-label={t('autoRefresh')}
            aria-pressed={state.autoRefresh} data-files-auto-refresh
            title={t(state.autoRefresh ? 'autoRefresh.disable' : 'autoRefresh.enable')}
            onClick={() => { setAutoRefresh(paneId, !state.autoRefresh) }}>
            {state.autoRefresh ? <IconPauseOutlineRegular /> : <IconPlayOutlineRegular />}
          </button>
        </span>
        <Tooltip label={t('reload')} shortcutKeys={tab.refreshShortcut?.keys} side="bottom" delayMs={500}>
          <button
            type="button"
            className={css.tool}
            aria-label={t('reload')}
            aria-keyshortcuts={tab.refreshShortcut?.aria}
            data-files-reload
            aria-busy={refreshing}
            disabled={refreshing}
            onClick={reload}
          >
            {refreshing ? <StateDot state="ongoing" /> : <IconRefreshOutlineRegular />}
          </button>
        </Tooltip>
        <Tooltip label={t('search.placeholder')} side="bottom" delayMs={500}>
          <button type="button" className={css.tool} aria-label={t('search.placeholder')}
            aria-expanded={searchBarOpen} data-files-search-toggle onClick={(event) => {
              if (searchBarOpen) { event.currentTarget.focus(); actions.searchBarShown(paneId, false) }
              else focus(paneId)
            }}><IconSearchOutlineRegular /></button>
        </Tooltip>
        {management?.listChanges !== undefined && <Tooltip label={t('file.changes')} side="bottom"><button type="button" className={css.tool}
          aria-label={t('file.changes')} aria-pressed={changesOpen} onClick={() => { setChangesOpen(value => !value) }}><IconDiffOutlineRegular /></button></Tooltip>}
        {management !== undefined && <WorkspaceActions root={state.root} operations={management}
          scope={`${sessionId}:${tab.id}:${state.root}:${scope ?? ''}`}
          directories={[...orderedLevels].flatMap(([parent, entries]) => entries.filter(entry => entry.type === 'directory' && !entry.shared)
            .map(entry => ({ parent, path: entryPath(state.root, parent, entry), name: entry.name })))}
          onBrowse={(path) => { if (path !== state.root && !state.expanded.includes(path)) toggle(paneId, path.slice(0, path.lastIndexOf('/')), path, state.expanded) }}
          onDropReady={bindDrop} selected={selectedEntry} onDismiss={() => { setSelectedEntry(undefined) }}
          onDownload={(entry) => { void download([entry]) }}
          onTrash={(entry) => { void trash([{ path: entry.path, name: entry.name ?? entry.path.split('/').at(-1) ?? '', directory: entry.directory }]) }}
          refresh={reload} t={t} />}
        {renderSlot('sidebar.right.tab.files.actions', {
          absolutePath: state.root,
        })}
      </div>
      {failureToast !== undefined && <Toast key={failureToast.sequence} text={failureToast.text}
        onDone={() => { setFailureToast(undefined) }} />}
      {undoToast !== undefined && <Toast key={`undo-${String(undoToast.sequence)}`} tone="success" holdMs={6000}
        text={t('file.trashed', { count: undoToast.count })}
        actions={[{ label: t('file.undo'), prefix: ' · ', onClick: () => { void undoTrash(undoToast.restore) } }]}
        onDone={() => { setUndoToast(undefined) }} />}
      {referenceError !== undefined && <p className={css.note} role="alert">{referenceError}</p>}
      {navigatorActive && !changesOpen && renderFactorySlot('sidebar.files.navigator', {
        useTabInfo, page: true, onOpen: openSearchResult,
      })}
      <div className={css.sortBar} hidden={changesOpen || navigatorActive} role="toolbar" aria-label={t('file.sort')}>
        {(['name', 'time'] as const).map(key => <Tooltip key={key}
          label={t(nextFileTreeSort(state.sort, key).direction === 'asc' ? 'file.sortAscending' : 'file.sortDescending')}
          side="bottom" portal>
          <Button size="sm" variant="ghost" className={css.sortButton} aria-pressed={state.sort.key === key}
            onClick={() => { selectionAnchor.current = undefined; actions.sort(paneId, key) }}>
            {t(key === 'name' ? 'file.name' : 'file.time')}
            <span className={css.sortDirection} aria-hidden="true">{(state.sort.key === key
              ? state.sort.direction : nextFileTreeSort(state.sort, key).direction) === 'asc'
              ? <IconChevronUpOutlineRegular /> : <IconChevronDownOutlineRegular />}</span>
          </Button>
        </Tooltip>)}
      </div>
      {!navigatorActive && <div
        ref={bodyRef}
        className={clsx(css.body, changesOpen && css.hiddenBody)}
        hidden={changesOpen}
        data-files-body
        data-files-view="tree"
        tabIndex={-1}
        onContextMenu={(event) => {
          if (management === undefined || selectionBusy) return
          event.preventDefault()
          const row = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-files-entry]') : null
          const entry = row === null ? undefined : visibleEntries.find(entry => entry.path === row.dataset.filesPath)
          setSelectedEntry({ path: entry?.path ?? state.root, name: entry?.name ?? rootLabel,
            directory: entry?.directory ?? true, shared: entry?.shared ?? false,
            rect: { left: event.clientX, top: event.clientY, right: event.clientX, bottom: event.clientY, width: 0, height: 0 } })
        }}
        onScroll={(event) => { scrolled(paneId, event.currentTarget.scrollTop) }}
      >
        {batchError !== undefined && <p className={css.batchError} role="alert">{batchError}</p>}
        <ul className={css.level}><Level path={state.root} tree={tree} /></ul>
      </div>}
      {!changesOpen && !navigatorActive && management !== undefined && (selectableEntries.length > 0 || selectedEntries.size > 0) && <div className={css.selectionBar} role="toolbar" aria-label={t('file.selection')}>
        <Checkbox className={css.selectAll} label={t('file.selectAll')} checked={allVisibleSelected}
          indeterminate={!allVisibleSelected && selectableEntries.some(entry => selectedEntries.has(entry.path))}
          disabled={selectionBusy}
          onChange={(checked) => { selectionAnchor.current = undefined; setSelectedEntries(checked
            ? new Map(selectableEntries.map(entry => [entry.path, entry])) : new Map()) }} />
        {batchSelection.length > 0 && <>
          <span className={css.selectionCount} aria-live="polite">{t('file.selectedCount', { count: selectedEntries.size })}</span>
          <div className={css.selectionActions}>
            <Tooltip label={t('file.referenceSelected')} side="top" portal>
              <Button variant="ghost" size="sm" className={css.selectionAction} icon={<span className={css.referenceGlyph} aria-hidden="true">@</span>}
                aria-label={t('file.referenceSelected')} disabled={selectionBusy}
                onMouseDown={(event) => { event.preventDefault() }} onClick={referenceSelected} />
            </Tooltip>
            <Tooltip label={t(downloading ? 'file.downloading' : 'file.downloadSelected')} side="top" portal>
              <Button variant="ghost" size="sm" className={css.selectionAction}
                icon={downloading ? <StateDot state="ongoing" /> : <IconDownloadOutlineRegular />}
                aria-label={t('file.downloadSelected')} aria-busy={downloading} disabled={selectionBusy}
                onClick={() => { void download(batchSelection) }} />
            </Tooltip>
            <Tooltip label={t('file.trashSelected')} side="top" portal>
              <Button variant="ghost" size="sm" className={css.selectionAction} icon={<IconTrashOutlineRegular />}
                aria-label={t('file.trashSelected')} disabled={selectionBusy}
                onClick={() => { void trash(batchSelection) }} />
            </Tooltip>
            <Tooltip label={t('file.clearSelection')} side="top" portal>
              <Button variant="ghost" size="sm" className={css.selectionAction} icon={<IconCloseOutlineRegular />}
                aria-label={t('file.clearSelection')} disabled={selectionBusy}
                onClick={() => { selectionAnchor.current = undefined; setSelectedEntries(new Map()) }} />
            </Tooltip>
          </div>
        </>}
      </div>}
      {changesOpen && tab.visible && management !== undefined && <FileChangesMenu
        useFileChanges={useFileChanges} compareFiles={management.compare} state={state}
        embedded={workspaceLabels.embedded} workspace={workspaceLabel?.root === state.root ? workspaceLabel : undefined}
        openFile={(path) => { tabActions.openResource(fileAddressFor(sessionId, state.root, path)) }}
        back={() => { setChangesOpen(false) }} t={t} />}
    </div>
  )
}
