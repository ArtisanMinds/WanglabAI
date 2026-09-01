import { type ReactNode, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { dshEmbedded } from '@deepseek-ai/dsh-client-runtime/client'
import type { SnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import {
  IconCheckOutline16, IconChevronDownOutline14, IconFolderClose16,
  IconFolderOpenOutline16, IconProjectAddOutline16,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { PropsLocale, PropsRuntime, InjectFace } from '@deepseek-ai/dsh-client-ui-slots'
import type {
  WorkspaceBindingState, WorkspaceFolder, WorkspaceSelection,
} from '../contract/slots.ts'
import css from './ProjectWorkspacePicker.module.css'

interface ProjectWorkspaceInjected {
  hooks: { workspaceBinding: SnapshotStore<WorkspaceBindingState | null> }
  bindWorkspace: (selection: WorkspaceSelection) => Promise<WorkspaceBindingState>
  draft: ProjectWorkspacePickerDraft
}

export interface ProjectWorkspacePickerDraft {
  query: string
  name: string
  description: string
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

/** OpenWebUI Workspace and nested Folder picker for the embedded draft hero. */
export function ProjectWorkspacePicker({
  open,
  anchorRef,
  onClose,
  useWorkspaceBinding,
  bindWorkspace,
  draft,
  t,
}: ProjectWorkspacePickerProps) {
  const embedded = dshEmbedded()
  const binding = useWorkspaceBinding(state => state)
  const popoverRef = useRef<HTMLDivElement>(null)
  const [position, setPosition] = useState<AnchorPosition | null>(null)
  const [query, setQuery] = useState(draft.query)
  const [name, setName] = useState(draft.name)
  const [description, setDescription] = useState(draft.description)
  const [createOpen, setCreateOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const projects = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase()
    const list = binding?.projects ?? []
    if (!needle) return list
    return list.filter(project => project.name.toLocaleLowerCase().includes(needle)
      || (project.description ?? '').toLocaleLowerCase().includes(needle)
      || (binding?.folders ?? []).some(folder => folder.projectId === project.id
        && folder.name.toLocaleLowerCase().includes(needle)))
  }, [binding?.folders, binding?.projects, query])

  const foldersByParent = useMemo(() => {
    const grouped = new Map<string, WorkspaceFolder[]>()
    for (const folder of binding?.folders ?? []) {
      if (folder.parentId === null) continue
      const children = grouped.get(folder.parentId) ?? []
      children.push(folder)
      grouped.set(folder.parentId, children)
    }
    return grouped
  }, [binding?.folders])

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
  }, [anchorRef, binding?.locked, createOpen, error, open, projects.length])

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
      if ('create' in selection) {
        draft.name = ''
        draft.description = ''
        setName('')
        setDescription('')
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
      <input
        className={css.input}
        value={query}
        placeholder={t('workspace.search')}
        aria-label={t('workspace.search')}
        onChange={(event) => {
          draft.query = event.currentTarget.value
          setQuery(draft.query)
        }}
        autoFocus
      />
      <div className={css.options}>
        <div className={css.section}>
          <button
            type="button"
            className={`${css.option} ${binding.projectId === null ? css.selected : ''}`}
            disabled={busy || binding.locked}
            aria-pressed={binding.projectId === null}
            onClick={() => { void select({ projectId: null, folderId: null }) }}
          >
            <IconFolderClose16 className={css.optionIcon} />
            <span className={css.optionCopy}>
              <strong>{t('workspace.conversationScope')}</strong>
              <small>{t('workspace.generalDescription')}</small>
            </span>
            {binding.projectId === null && <IconCheckOutline16 className={css.check} />}
          </button>
        </div>
        <div className={css.section}>
          <div className={css.sectionLabel}>{t('workspace.projectsGroup')}</div>
          {projects.map(project => {
            const rootSelected = binding.projectId === project.id
              && binding.folderId === (project.folderId ?? null)
            const renderChildren = (parentId: string, depth: number): ReactNode => (
              (foldersByParent.get(parentId) ?? []).map(folder => {
                const selected = binding.projectId === project.id && binding.folderId === folder.id
                return (
                  <div key={folder.id}>
                    <button
                      type="button"
                      className={`${css.option} ${selected ? css.selected : ''}`}
                      style={{ paddingLeft: 7 + depth * 18 }}
                      disabled={busy || binding.locked}
                      aria-pressed={selected}
                      onClick={() => { void select({ projectId: project.id, folderId: folder.id }) }}
                    >
                      <IconFolderClose16 className={css.optionIcon} />
                      <span className={css.optionCopy}><strong>{folder.name}</strong></span>
                      {selected && <IconCheckOutline16 className={css.check} />}
                    </button>
                    {renderChildren(folder.id, depth + 1)}
                  </div>
                )
              })
            )
            return (
              <div key={project.id}>
                <button
                  type="button"
                  className={`${css.option} ${rootSelected ? css.selected : ''}`}
                  disabled={busy || binding.locked}
                  aria-pressed={rootSelected}
                  onClick={() => {
                    void select({ projectId: project.id, folderId: project.folderId ?? null })
                  }}
                >
                  <IconFolderOpenOutline16 className={css.optionIcon} />
                  <span className={css.optionCopy}>
                    <strong>{project.name}</strong>
                    {project.description && <small>{project.description}</small>}
                  </span>
                  {rootSelected && <IconCheckOutline16 className={css.check} />}
                </button>
                {project.folderId ? renderChildren(project.folderId, 1) : null}
              </div>
            )
          })}
        </div>
      </div>
      <div className={css.createSection}>
        <button
          type="button"
          className={css.createToggle}
          aria-expanded={createOpen}
          disabled={busy || binding.locked}
          onClick={() => { setCreateOpen(value => !value) }}
        >
          <IconProjectAddOutline16 className={css.optionIcon} />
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
            <input
              className={css.input}
              value={description}
              placeholder={t('workspace.newDescription')}
              aria-label={t('workspace.newDescription')}
              onChange={(event) => {
                draft.description = event.currentTarget.value
                setDescription(draft.description)
              }}
            />
            <button
              type="button"
              className={css.createButton}
              disabled={busy || binding.locked || name.trim() === ''}
              onClick={() => {
                void select({ create: { name: name.trim(), ...(description.trim() ? { description: description.trim() } : {}) } })
              }}
            >
              {busy ? t('workspace.creating') : t('workspace.create')}
            </button>
          </div>
        )}
      </div>
      {binding.locked && <div className={css.notice}>{t('workspace.fixedAfterStart')}</div>}
      {error && <div className={css.error} role="alert">{error}</div>}
    </div>
  )
}
