import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { dshEmbedded } from '@deepseek-ai/dsh-client-runtime/client'
import type { DirectoryListing, SnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import {
  IconCheckOutline16, IconChevronDownOutline14, IconFolderClose16,
  IconFolderOpenOutline16,
  IconChevronLeftOutline14, IconChevronRightOutline14, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { PropsLocale, PropsRuntime, InjectFace } from '@deepseek-ai/dsh-client-ui-slots'
import type {
  WorkspaceBindingState, WorkspaceSelection,
} from '../contract/slots.ts'
import css from './ProjectWorkspacePicker.module.css'

interface ProjectWorkspaceInjected {
  hooks: { workspaceBinding: SnapshotStore<WorkspaceBindingState | null> }
  bindWorkspace: (selection: WorkspaceSelection) => Promise<WorkspaceBindingState>
  listDirectory: (path: string, signal: AbortSignal) => Promise<DirectoryListing>
  draft: ProjectWorkspacePickerDraft
}

export interface ProjectWorkspacePickerDraft {
  query: string
  name: string
}

type ProjectWorkspacePickerProps = PropsRuntime<'conversation.hero.workspace'>
  & PropsLocale<'conversation'>
  & InjectFace<ProjectWorkspaceInjected>

interface AnchorPosition {
  top: number
  left: number
  maxHeight: number
}

const VIEWPORT_MARGIN = 12
const ANCHOR_GAP = 6
const POPOVER_WIDTH = 320
const POPOVER_MAX_HEIGHT = 460

/** Native OpenWebUI Folder picker for the embedded draft hero. */
export function ProjectWorkspacePicker({
  open,
  anchorRef,
  onClose,
  useWorkspaceBinding,
  bindWorkspace,
  listDirectory,
  draft,
  t,
}: ProjectWorkspacePickerProps) {
  const embedded = dshEmbedded()
  const binding = useWorkspaceBinding(state => state)
  const popoverRef = useRef<HTMLDivElement>(null)
  const [position, setPosition] = useState<AnchorPosition | null>(null)
  const [query, setQuery] = useState(draft.query)
  const [name, setName] = useState(draft.name)
  const [browsePath, setBrowsePath] = useState<string | null>(null)
  const [listing, setListing] = useState<DirectoryListing | null>(null)
  const [loadingDirectory, setLoadingDirectory] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const folders = useMemo(() => {
    const source = binding?.folders ?? []
    const needle = query.trim().toLocaleLowerCase()
    return source.filter(folder => (folder.label ?? folder.name).toLocaleLowerCase().includes(needle))
  }, [binding?.folders, query])

  useEffect(() => {
    if (!open || browsePath === null) return
    const controller = new AbortController()
    setLoadingDirectory(true)
    setListing(null)
    setError(null)
    void listDirectory(browsePath, controller.signal).then((value) => {
      if (!controller.signal.aborted) setListing(value)
    }).catch((reason: unknown) => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason))
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingDirectory(false)
    })
    return () => { controller.abort() }
  }, [open, browsePath, binding?.root, listDirectory])

  useLayoutEffect(() => {
    if (!open) return
    const update = (): void => {
      const rect = anchorRef?.current?.getBoundingClientRect()
      if (rect === undefined) return
      const width = popoverRef.current?.offsetWidth
        || Math.min(POPOVER_WIDTH, Math.max(0, window.innerWidth - VIEWPORT_MARGIN * 2))
      const height = popoverRef.current?.offsetHeight
        || Math.min(POPOVER_MAX_HEIGHT, Math.max(0, window.innerHeight - VIEWPORT_MARGIN * 2))
      const above = Math.max(0, rect.top - VIEWPORT_MARGIN - ANCHOR_GAP)
      const below = Math.max(0, window.innerHeight - rect.bottom - VIEWPORT_MARGIN - ANCHOR_GAP)
      // Keep the picker above the composer when it fits.  A hero anchor can
      // also sit near the top edge, where the old above-only calculation
      // produced a zero-height, invisible menu; use the larger side then.
      const placeAbove = above >= Math.min(height, POPOVER_MAX_HEIGHT) || above >= below
      const maxHeight = Math.max(0, Math.min(
        POPOVER_MAX_HEIGHT,
        placeAbove ? above : below,
      ))
      const renderedHeight = Math.min(height, maxHeight)
      setPosition({
        top: placeAbove
          ? Math.max(VIEWPORT_MARGIN, rect.top - ANCHOR_GAP - renderedHeight)
          : Math.min(
            Math.max(VIEWPORT_MARGIN, rect.bottom + ANCHOR_GAP),
            Math.max(VIEWPORT_MARGIN, window.innerHeight - maxHeight - VIEWPORT_MARGIN),
          ),
        left: Math.max(VIEWPORT_MARGIN, Math.min(rect.left, window.innerWidth - width - VIEWPORT_MARGIN)),
        maxHeight,
      })
    }
    update()
    window.addEventListener('resize', update)
    window.addEventListener('scroll', update, true)
    return () => {
      window.removeEventListener('resize', update)
      window.removeEventListener('scroll', update, true)
    }
  }, [anchorRef, binding?.locked, browsePath, createOpen, error, folders.length, listing, open])

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: PointerEvent): void => {
      if (!(event.target instanceof Node)) return
      if (popoverRef.current?.contains(event.target) === true) return
      if (anchorRef?.current?.contains(event.target) === true) return
      onClose()
    }
    const closeOnEscape = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [anchorRef, onClose, open])

  useEffect(() => {
    if (open) return
    draft.query = ''
    setQuery('')
    setCreateOpen(false)
    setBrowsePath(null)
    setListing(null)
    setPosition(null)
    setError(null)
  }, [draft, open])

  if (!embedded || !open) return null

  if (binding === null) {
    return (
      <div
        ref={popoverRef}
        className={css.popover}
        role="status"
        aria-label={t('workspace.select')}
        style={position === null
          ? { top: 0, left: 0, visibility: 'hidden' }
          : { top: position.top, left: position.left, maxHeight: position.maxHeight }}
      >
        <div className={css.notice}>{t('workspace.loading')}</div>
      </div>
    )
  }

  const select = async (selection: WorkspaceSelection): Promise<void> => {
    if (busy || binding.locked) return
    setBusy(true)
    setError(null)
    try {
      await bindWorkspace(selection)
      if ('createFolder' in selection) {
        draft.name = ''
        setName('')
      }
      onClose()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      ref={popoverRef}
      className={css.popover}
      role="dialog"
      aria-label={t('workspace.select')}
      style={position === null
        ? { top: 0, left: 0, visibility: 'hidden' }
        : { top: position.top, left: position.left, maxHeight: position.maxHeight }}
      onMouseDown={(event) => { event.stopPropagation() }}
    >
      {browsePath === null ? <input
        className={css.input}
        value={query}
        placeholder={t('workspace.search')}
        aria-label={t('workspace.search')}
        onChange={(event) => {
          draft.query = event.currentTarget.value
          setQuery(draft.query)
        }}
        autoFocus
      /> : (
        <div className={css.directoryHeader}>
          <Tooltip label={t('workspace.back')}>
            <button
              type="button"
              className={css.backButton}
              aria-label={t('workspace.back')}
              disabled={busy}
              onClick={() => {
                setError(null)
                setBrowsePath(browsePath === binding.root ? null : browsePath.slice(0, browsePath.lastIndexOf('/')))
              }}
            ><IconChevronLeftOutline14 /></button>
          </Tooltip>
          <span className={css.directoryLabel} title={browsePath}>
            {binding.label ?? t('workspace.conversation')}{browsePath.slice(binding.root.length)}
          </span>
        </div>
      )}
      <div className={css.options}>
        {browsePath !== null ? (
          <div className={css.section}>
            {loadingDirectory && <div className={css.notice} role="status">{t('workspace.loading')}</div>}
            {listing !== null && !listing.entries.some(entry => entry.kind === 'directory')
              && <div className={css.notice}>{t('workspace.noSubdirectories')}</div>}
            {listing?.entries.filter(entry => entry.kind === 'directory').map(entry => (
              <button
                key={entry.path}
                type="button"
                className={css.option}
                disabled={busy}
                onClick={() => { setBrowsePath(entry.path) }}
              >
                <IconFolderClose16 className={css.optionIcon} />
                <span className={css.optionCopy}><strong>{entry.name}</strong></span>
                <IconChevronRightOutline14 />
              </button>
            ))}
          </div>
        ) : <>
          <div className={css.section}>
            <button
              type="button"
              className={`${css.option} ${binding.folderId == null ? css.selected : ''}`}
              disabled={busy || binding.locked}
              aria-pressed={binding.folderId == null}
              onClick={() => { void select({ projectId: null, folderId: null }) }}
            >
              <IconFolderClose16 className={css.optionIcon} />
              <span className={css.optionCopy}>
                <strong>{t('workspace.conversationScope')}</strong>
                <small>{t('workspace.generalDescription')}</small>
              </span>
              {binding.folderId == null && <IconCheckOutline16 className={css.check} />}
            </button>
          </div>
          <div className={css.section}>
            <div className={css.sectionLabel}>{t('workspace.foldersGroup')}</div>
            {folders.map((folder) => {
              const selected = binding.folderId === folder.id
              return (
                <button
                  key={folder.id}
                  type="button"
                  className={`${css.option} ${selected ? css.selected : ''}`}
                  title={folder.root}
                  disabled={busy || binding.locked}
                  aria-pressed={selected}
                  onClick={() => {
                    void select({ projectId: folder.projectId, folderId: folder.id })
                  }}
                >
                  {selected
                    ? <IconFolderOpenOutline16 className={css.optionIcon} />
                    : <IconFolderClose16 className={css.optionIcon} />}
                  <span className={css.optionCopy}><strong>{folder.label ?? folder.name}</strong></span>
                  {selected && <IconCheckOutline16 className={css.check} />}
                </button>
              )
            })}
          </div>
        </>}
      </div>
      {browsePath !== null ? (
        <button
          type="button"
          className={css.createButton}
          disabled={busy || loadingDirectory || listing === null || binding.locked}
          onClick={() => { if (listing !== null) void select({ directory: listing.path }) }}
        >{t('workspace.useDirectory')}</button>
      ) : <div className={css.createSection}>
        {binding.folderId != null && <button
          type="button"
          className={css.createToggle}
          disabled={busy || binding.locked}
          onClick={() => { setBrowsePath(binding.root); setCreateOpen(false) }}
        >
          <IconFolderOpenOutline16 className={css.optionIcon} />
          <span>{t('workspace.browse')}</span>
          <IconChevronRightOutline14 className={css.createChevron} />
        </button>}
        <button
          type="button"
          className={css.createToggle}
          aria-expanded={createOpen}
          disabled={busy || binding.locked}
          onClick={() => { setCreateOpen(value => !value) }}
        >
          <IconFolderOpenOutline16 className={css.optionIcon} />
          <span>{t('workspace.new')}</span>
          <IconChevronDownOutline14 className={`${css.createChevron} ${createOpen ? css.expanded : ''}`} />
        </button>
        {createOpen && (
          <div className={css.create}>
            <input
              className={css.input}
              value={name}
              placeholder={t('workspace.newName')}
              aria-label={t('workspace.newName')}
              onChange={(event) => {
                draft.name = event.currentTarget.value
                setName(draft.name)
              }}
              autoFocus
            />
            <button
              type="button"
              className={css.createButton}
              disabled={busy || binding.locked || name.trim() === ''}
              onClick={() => {
                void select({ createFolder: { name: name.trim() } })
              }}
            >
              {busy ? t('workspace.creating') : t('workspace.create')}
            </button>
          </div>
        )}
      </div>}
      {binding.locked && <div className={css.notice}>{t('workspace.fixedAfterStart')}</div>}
      {error && <div className={css.error} role="alert">{error}</div>}
    </div>
  )
}
