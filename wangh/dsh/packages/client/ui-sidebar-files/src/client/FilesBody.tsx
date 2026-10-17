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
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import clsx from 'clsx'
import type { RemoteFailure } from '@deepseek-ai/dsh-api-remotes/client'
import type {
  PropsLocale, PropsRenderSlots, PropsRuntime, PropsStore, TranslateNS, InjectFace,
} from '@deepseek-ai/dsh-client-ui-slots'
import {
  FileTypeIcon, IconFolderCloseRegular, IconFolderOpenRegular, IconRefreshOutlineRegular, Tooltip, Toast, classifyFileType,
  StateDot, IconEllipsisOutlineRegular, IconPauseOutlineRegular, IconPlayOutlineRegular, IconDiffOutlineRegular, PathLabel,
} from '@deepseek-ai/dsh-client-ui-primitives'
import { fileAddressFor } from '@deepseek-ai/dsh-util-workspace-path'
import type { WorkspaceDirectoryEntry } from '@deepseek-ai/dsh-api-workspace-files/types'
import { entryPath } from './entry-path.ts'
import type { installWorkspaceLabels } from './workspace-labels.ts'
import type { FilesInjected } from './face.ts'
import type {} from './locales.ts'
import type { FilesTabState, createFilesStore } from './store.ts'
import { FileChangesMenu } from './FileChangesMenu.tsx'
import type { FileChangesInjected } from './FileChangesMenu.tsx'
import { WorkspaceActions } from './WorkspaceActions.tsx'
import type { EntrySelection } from './WorkspaceActions.tsx'
import css from './FilesBody.module.css'

/** The body's composed props: the tab it draws, its store, its face, and its copy. */
export type FilesBodyProps =
  & PropsRuntime<'sidebar.right.pane.tab'>
  & PropsRenderSlots<'sidebar.right.tab.files.actions'>
  & PropsStore<ReturnType<typeof createFilesStore>>
  & FilesInjected
  & FileChangesInjected
  & InjectFace<{ hooks: { workspaceLabels: ReturnType<typeof installWorkspaceLabels> } }>
  & PropsLocale<'sidebarFiles'>

/** Natural, case-insensitive name order, so `file2` precedes `file10`. */
const byName = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

/**
 * Order one level's entries for display: directories first, then everything
 * else, each group by name. The endpoint's order is a listing fact; this is the
 * reader's.
 * @param entries - the listing as the endpoint returned it.
 * @returns a new array, directories first, then by name within each group.
 */
export function orderEntries(entries: readonly WorkspaceDirectoryEntry[]): WorkspaceDirectoryEntry[] {
  return [...entries].sort((left, right) => {
    const group = Number(right.type === 'directory') - Number(left.type === 'directory')
    return group !== 0 ? group : byName.compare(left.name, right.name)
  })
}

/**
 * Say why a directory could not be listed, in terms of the directory.
 * @param t - namespace-bound translate.
 * @param failure - the settled Remote failure.
 * @returns the line to show under the directory.
 */
export function failureLine(t: TranslateNS<'sidebarFiles'>, failure: RemoteFailure): string {
  switch (failure.code) {
    case 'workspace-file/not-found': return t('error.notFound')
    case 'workspace-file/outside-workspace': return t('error.outsideWorkspace')
    case 'workspace-file/not-directory': return t('error.notDirectory')
    // Carrier and unclassified host failures reach the reader as themselves:
    // this tree knows nothing useful to add to a transport-level message.
    default: return t('error.unavailable', { message: failure.message })
  }
}

/** What every level shares: the tab's tree and the two gestures. */
interface TreeContext {
  readonly onReference: (path: string, directory: boolean, label: string) => void
  readonly onManage?: (selection: EntrySelection) => void
  readonly state: FilesTabState
  readonly onToggle: (parent: string, path: string) => void
  readonly onOpen: (path: string) => void
  readonly t: TranslateNS<'sidebarFiles'>
}

/** One entry's row, and its children when it is an expanded directory. */
function Entry({ parent, entry, tree }: { parent: string; entry: WorkspaceDirectoryEntry; tree: TreeContext }): ReactNode {
  const path = entryPath(tree.state.root, parent, entry)
  const reference = <Tooltip label={tree.t('file.reference')} side="top"><button type="button" className={clsx(css.entryTool, css.referenceTool)}
    aria-label={`${tree.t('file.reference')}: ${entry.name}`} onMouseDown={(event) => { event.preventDefault() }}
    onClick={() => { tree.onReference(entry.absolute_path ?? path, entry.type === 'directory', entry.name) }}>@</button></Tooltip>
  const manager = tree.onManage === undefined ? null : <Tooltip label={tree.t('file.actions')} side="top">
    <button type="button" className={css.entryTool} aria-label={`${tree.t('file.actions')}: ${entry.name}`}
      onClick={(event) => {
        const rect = event.currentTarget.getBoundingClientRect()
        tree.onManage?.({ path, name: entry.name, shared: entry.shared === true, directory: entry.type === 'directory', rect: {
          left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom, width: rect.width, height: rect.height,
        } })
      }}><IconEllipsisOutlineRegular /></button>
  </Tooltip>
  if (entry.type === 'directory') {
    const expanded = tree.state.expanded.includes(path)
    return (
      <li className={css.item} data-files-entry="directory" data-files-path={path}>
        <button type="button" className={css.row} aria-expanded={expanded} onClick={() => { tree.onToggle(parent, path) }}>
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
      <li className={css.item} data-files-entry="file" data-files-path={path}>
        <button type="button" className={css.row} onClick={() => { tree.onOpen(path) }}>
          <FileTypeIcon kind={classifyFileType(entry.name)} size={16} className={css.fileIcon} />
          <span className={css.name}>{entry.name}</span>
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
  const entries = orderEntries(level.level.entries)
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
  start, refresh, setAutoRefresh, toggle, t, renderSlot, management, useWorkspaceLabels, useFileChanges, insertReference, inputActions,
}: FilesBodyProps): ReactNode {
  const { tab } = useTabInfo()
  const reportedFailures = useRef(new WeakSet<RemoteFailure>())
  const [failureToast, setFailureToast] = useState<{ text: string; sequence: number }>()
  const [referenceError, setReferenceError] = useState<string>()
  const [selectedEntry, setSelectedEntry] = useState<EntrySelection>()
  const [changesOpen, setChangesOpen] = useState(false)
  const acceptDrop = useRef<((transfer: DataTransfer) => void) | undefined>(undefined)
  const bindDrop = useCallback((accept: ((transfer: DataTransfer) => void) | undefined) => { acceptDrop.current = accept }, [])
  useEffect(() => tab.actions.bindCommands({ refresh: () => {
    refresh(tab.id)
    if (changesOpen) management?.listChanges?.()
  } }), [tab.actions, tab.id, refresh, changesOpen, management])
  const { signal, actions: tabActions } = tab
  const workspaceLabels = useWorkspaceLabels(value => value)
  const workspaceLabel = workspaceLabels.bySession[sessionId]
  const scope = workspaceLabel?.scope
  const cwd = useSessions(sessions => sessions.byId[sessionId]?.cwd)
  const state = useStore(store => store.byTab[tab.id])
  useEffect(() => { setSelectedEntry(undefined); setChangesOpen(false) }, [tab.id, sessionId, scope])
  useEffect(() => {
    const failures = Object.values(state?.levels ?? {}).flatMap(level => level.kind === 'loading' || level.failure === undefined ? [] : [level.failure])
    for (const failure of failures) {
      if (reportedFailures.current.has(failure)) continue
      reportedFailures.current.add(failure)
      setFailureToast(previous => ({ text: failureLine(t, failure), sequence: (previous?.sequence ?? 0) + 1 }))
    }
  }, [state?.levels, t])
  const bodyRef = useRef<HTMLDivElement>(null)
  const scrollTopRef = useRef(0)
  // Come back where the reader was: loaded levels outlive the body in the
  // store, so a remounted tree lays out at its full height before this runs
  // and the stored offset re-lands exactly. A fresh tree stores 0.
  const seeded = state !== undefined
  useLayoutEffect(() => {
    const body = bodyRef.current
    if (seeded && body !== null) {
      body.scrollTop = state.scrollTop
      scrollTopRef.current = body.scrollTop
    }
  }, [seeded])
  // Scrolling only moves the ref; the store hears about it once, on unmount,
  // so a scroll neither re-renders the tree nor writes after the owner's
  // abort has forgotten the bucket.
  useEffect(() => () => {
    if (seeded && !signal.aborted) actions.scrolled(tab.id, scrollTopRef.current)
  }, [seeded, signal, tab.id, actions])
  useEffect(() => {
    // A bucket gone because the record aborted must not be re-seeded by a
    // component that has not unmounted yet.
    if (cwd === undefined || signal.aborted) return
    start(tab.id, cwd, signal, scope)
  }, [cwd, tab.id, signal, start, scope])

  if (cwd === undefined) {
    return (
      <div className={css.status} data-files-state="no-workspace">
        <p className={css.statusLine}>{t('noWorkspace')}</p>
      </div>
    )
  }
  if (state === undefined) return null
  const tree: TreeContext = {
    onReference: (path, directory, label) => {
      const span = inputActions?.captureInsertion()
      const inserted = span !== undefined && insertReference?.(path, directory, span, label) === true
      setReferenceError(inserted ? undefined : t('file.referenceUnavailable'))
    },
    ...(management === undefined ? {} : { onManage: setSelectedEntry }),
    state,
    onToggle: (parent, path) => { toggle(tab.id, parent, path, state.expanded, signal) },
    // Every row is under the tree's root, so its address is session-relative.
    onOpen: (path) => { tabActions.openResource(fileAddressFor(sessionId, state.root, path)) },
    t,
  }
  const rootLabel = !workspaceLabels.embedded ? state.root
    : workspaceLabel?.root === state.root ? workspaceLabel.label ?? t('workspace.default')
      : t('workspace.default')
  const refreshing = Object.values(state.levels).some(level => level.kind === 'loading' || level.kind === 'ready' && level.refreshing)
  const reload = (): void => {
    refresh(tab.id)
    if (changesOpen) management?.listChanges?.()
  }
  return (
    <div className={css.root} data-files-state="tree" data-files-root={state.root}
      onDragOver={(event) => { if (event.dataTransfer.types.includes('Files')) { event.preventDefault(); event.stopPropagation() } }}
      onDrop={(event) => { if (event.dataTransfer.types.includes('Files')) { event.preventDefault(); event.stopPropagation(); acceptDrop.current?.(event.dataTransfer) } }}>
      <div className={css.header}>
        <PathLabel path={rootLabel} className={css.path} data-files-path />
        <span hidden>
          <button type="button" className={css.tool} aria-label={t('autoRefresh')}
            aria-pressed={state.autoRefresh} data-files-auto-refresh
            title={t(state.autoRefresh ? 'autoRefresh.disable' : 'autoRefresh.enable')}
            onClick={() => { setAutoRefresh(tab.id, !state.autoRefresh) }}>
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
        {management?.listChanges !== undefined && <Tooltip label={t('file.changes')} side="bottom"><button type="button" className={css.tool}
          aria-label={t('file.changes')} aria-pressed={changesOpen} onClick={() => { setChangesOpen(true) }}><IconDiffOutlineRegular /></button></Tooltip>}
        {management !== undefined && <WorkspaceActions root={state.root} operations={management}
          scope={`${sessionId}:${tab.id}:${state.root}:${scope ?? ''}`}
          onDropReady={bindDrop} selected={selectedEntry} onDismiss={() => { setSelectedEntry(undefined) }} refresh={reload} t={t} />}
        {renderSlot('sidebar.right.tab.files.actions', {
          absolutePath: state.root,
        })}
      </div>
      {failureToast !== undefined && <Toast key={failureToast.sequence} text={failureToast.text}
        onDone={() => { setFailureToast(undefined) }} />}
      {referenceError !== undefined && <p className={css.note} role="alert">{referenceError}</p>}
      <div
        ref={bodyRef}
        className={clsx(css.body, changesOpen && css.hiddenBody)}
        hidden={changesOpen}
        data-files-body
        onScroll={(event) => { scrollTopRef.current = event.currentTarget.scrollTop }}
      >
        <ul className={css.level}><Level path={state.root} tree={tree} /></ul>
      </div>
      {changesOpen && tab.visible && management !== undefined && <FileChangesMenu
        useFileChanges={useFileChanges} compareFiles={management.compare} state={state}
        files={Object.entries(state.levels).flatMap(([parent, level]) => level.kind === 'ready'
          ? level.level.entries.filter(entry => entry.type === 'file').map(entry => entryPath(state.root, parent, entry)) : [])}
        openFile={(path) => { tabActions.openResource(fileAddressFor(sessionId, state.root, path)) }}
        back={() => { setChangesOpen(false) }} t={t} />}
    </div>
  )
}
