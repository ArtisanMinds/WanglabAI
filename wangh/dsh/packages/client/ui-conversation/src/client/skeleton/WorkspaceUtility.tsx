import { IconFolderOpenOutline16 } from '@deepseek-ai/dsh-client-ui-primitives'
import { useEffect, useRef } from 'react'
import type { PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type { ConversationHeaderActionOwnerProps } from '../contract/slots.ts'
import css from './WorkspaceUtility.module.css'

export type WorkspaceUtilityProps =
  PropsRuntime<'conversation.session.header.utilities'>
  & PropsLocale<'conversation'>
  & ConversationHeaderActionOwnerProps
  & { open: () => void }

/** Opens the resident right-side workspace drawer without replacing Chat. */
export function WorkspaceUtility({ open, t }: WorkspaceUtilityProps) {
  const openedFromQuery = useRef(false)
  useEffect(() => {
    // Slot injection may recreate `open` while the session store settles. The
    // URL hint is a one-shot navigation intent, so it must not reopen the
    // drawer on every render and churn the layout store.
    if (openedFromQuery.current) return
    if (typeof window !== 'undefined'
      && new URLSearchParams(window.location.search).get('surface') === 'workspace') {
      openedFromQuery.current = true
      open()
    }
  }, [open])
  return (
    <button
      type="button"
      className={css.button}
      aria-label={t('workspace.open')}
      title={t('workspace.open')}
      onClick={open}
    >
      <IconFolderOpenOutline16 />
    </button>
  )
}
