import { useEffect, useMemo, useState } from 'react'
import type { SnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import type { PropsLocale, PropsRuntime, InjectFace } from '@deepseek-ai/dsh-client-ui-slots'
import type { WorkspaceBindingState, WorkspaceSelection } from '../contract/slots.ts'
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
}

/** WangH's project picker. DSH workspaces are deliberately not exposed here. */
export function ProjectWorkspacePicker({
  open,
  anchorRef,
  onClose,
  useWorkspaceBinding,
  bindWorkspace,
  draft,
  t,
}: ProjectWorkspacePickerProps) {
  const binding = useWorkspaceBinding(state => state)
  const [position, setPosition] = useState<AnchorPosition | null>(null)
  const [query, setQuery] = useState(draft.query)
  const [name, setName] = useState(draft.name)
  const [description, setDescription] = useState(draft.description)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    const update = (): void => {
      const rect = anchorRef?.current?.getBoundingClientRect()
      if (rect === undefined) return
      const width = Math.min(320, Math.max(260, window.innerWidth - 24))
      setPosition({
        top: Math.min(window.innerHeight - 16, rect.bottom + 6),
        left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)),
      })
    }
    update()
    window.addEventListener('resize', update)
    window.addEventListener('scroll', update, true)
    return () => {
      window.removeEventListener('resize', update)
      window.removeEventListener('scroll', update, true)
    }
  }, [anchorRef, open])

  useEffect(() => {
    if (open) return
    draft.query = ''
    setQuery('')
    setError(null)
  }, [draft, open])

  const projects = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase()
    const list = binding?.projects ?? []
    if (!needle) return list
    return list.filter(project => project.name.toLocaleLowerCase().includes(needle)
      || (project.description ?? '').toLocaleLowerCase().includes(needle))
  }, [binding?.projects, query])

  if (!open || binding === null || position === null) return null

  const select = async (selection: WorkspaceSelection): Promise<void> => {
    if (busy || binding.locked) return
    setBusy(true)
    setError(null)
    try {
      await bindWorkspace(selection)
      if (typeof selection === 'object' && selection !== null) {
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
      className={css.popover}
      role="dialog"
      aria-label={t('workspace.select')}
      style={{ top: position.top, left: position.left }}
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
      <button
        type="button"
        className={`${css.option} ${binding.projectId === null ? css.selected : ''}`}
        disabled={busy || binding.locked}
        onClick={() => { void select(null) }}
      >
        <strong>{t('workspace.conversationScope')}</strong>
        <small>{t('workspace.generalDescription')}</small>
      </button>
      {projects.map(project => (
        <button
          type="button"
          key={project.id}
          className={`${css.option} ${binding.projectId === project.id ? css.selected : ''}`}
          disabled={busy || binding.locked}
          onClick={() => { void select(project.id) }}
        >
          <strong>{project.name}</strong>
          {project.description && <small>{project.description}</small>}
        </button>
      ))}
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
          {busy ? t('workspace.creating') : t('workspace.new')}
        </button>
      </div>
      {binding.locked && <div className={css.notice}>{t('workspace.fixedAfterStart')}</div>}
      {error && <div className={css.error} role="alert">{error}</div>}
    </div>
  )
}
