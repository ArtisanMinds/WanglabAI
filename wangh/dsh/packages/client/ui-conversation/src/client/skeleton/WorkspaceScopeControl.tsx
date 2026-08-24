import { useState } from 'react'
import { IconFolderOpenOutline16 } from '@deepseek-ai/dsh-client-ui-primitives'
import type { SnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type { WorkspaceBindingState } from '../contract/slots.ts'
import css from './WorkspaceScopeControl.module.css'

interface WorkspaceScopeControlInjected {
  hooks: { workspaceBinding: SnapshotStore<WorkspaceBindingState | null> }
  bindWorkspace: (projectId: number | null) => Promise<WorkspaceBindingState>
}

type WorkspaceScopeControlProps = PropsRuntime<'conversation.input.left'>
  & PropsLocale<'conversation'>
  & InjectFace<WorkspaceScopeControlInjected>

/** Select the file and Terminal scope before the first prompt starts. */
export function WorkspaceScopeControl({ session, useWorkspaceBinding, bindWorkspace, t }: WorkspaceScopeControlProps) {
  const binding = useWorkspaceBinding(state => state)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (binding === null || binding.locked || !session.blank) return null

  const select = async (raw: string): Promise<void> => {
    const projectId = raw === '' ? null : Number(raw)
    if (busy || projectId === binding.projectId) return
    setBusy(true)
    setError(null)
    try {
      await bindWorkspace(projectId)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <label
      className={css.root}
      data-workspace-scope=""
      title={error ?? t('workspace.fixedAfterStart')}
    >
      <IconFolderOpenOutline16 className={css.icon} />
      <select
        className={css.select}
        value={binding.projectId ?? ''}
        disabled={busy}
        aria-label={t('workspace.select')}
        aria-invalid={error === null ? undefined : true}
        onChange={(event) => { void select(event.currentTarget.value) }}
      >
        <option value="">{t('workspace.conversationScope')}</option>
        {binding.projects.length > 0 && (
          <optgroup label={t('workspace.projectsGroup')}>
            {binding.projects.map(project => (
              <option key={project.id} value={project.id}>
                {t('workspace.projectScope', { name: project.name })}
              </option>
            ))}
          </optgroup>
        )}
      </select>
    </label>
  )
}
