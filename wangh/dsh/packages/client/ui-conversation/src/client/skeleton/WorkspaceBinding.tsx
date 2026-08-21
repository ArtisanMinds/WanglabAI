import { useState } from 'react'
import {
  IconFolderOpenOutline16,
  IconSettingsOutline16,
  Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { DetailsInjected } from '../contract/slots.ts'
import css from './WorkspaceBinding.module.css'

type WorkspaceBindingProps = Pick<DetailsInjected, 'workspaceBinding' | 'bindWorkspace'> & {
  t: TranslateNS<'conversation'>
}

export function WorkspaceBinding({ workspaceBinding: binding, bindWorkspace, t }: WorkspaceBindingProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (binding === null) return null
  const selectWorkspace = async (projectId: number | null): Promise<void> => {
    if (busy || binding.locked || projectId === binding.projectId) return
    setBusy(true)
    setError(null)
    try {
      await bindWorkspace(projectId)
    } catch (reason) {
      setBusy(false)
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }

  return (
    <div className={css.root} data-workspace-binding="">
      <div className={css.controls}>
        <IconFolderOpenOutline16 className={css.icon} />
        <select
          className={css.select}
          value={binding.projectId ?? ''}
          disabled={busy || binding.locked}
          aria-label={t('workspace.select')}
          title={binding.locked ? t('workspace.locked') : t('workspace.select')}
          onChange={(event) => {
            const value = event.currentTarget.value
            void selectWorkspace(value === '' ? null : Number(value))
          }}
        >
          <option value="">{t('workspace.conversation')}</option>
          {binding.projects.map(project => (
            <option key={project.id} value={project.id}>{project.name}</option>
          ))}
        </select>
        <Tooltip label={t('workspace.manage')} side="bottom" delayMs={400}>
          <a
            className={css.manage}
            href="/projects"
            target="_top"
            aria-label={t('workspace.manage')}
          >
            <IconSettingsOutline16 />
          </a>
        </Tooltip>
      </div>
      <div className={css.path} title={binding.root}>{binding.root}</div>
      {error !== null && <div className={css.error} role="alert">{error}</div>}
    </div>
  )
}
