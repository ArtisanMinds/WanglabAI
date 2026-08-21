import {
  IconFolderOpenOutline16, IconTerminalOutline16, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import { useEffect, useRef } from 'react'
import type { PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type { ConversationHeaderActionOwnerProps } from '../contract/slots.ts'
import css from './WorkspaceUtility.module.css'

export type WorkspaceUtilityProps =
  PropsRuntime<'conversation.session.header.utilities'>
  & PropsLocale<'conversation'>
  & ConversationHeaderActionOwnerProps
  & { openWorkspace: () => void; openTerminal: () => void }

/** Opens the resident right-side workspace drawer without replacing Chat. */
export function WorkspaceUtility({ openWorkspace, openTerminal, t }: WorkspaceUtilityProps) {
  const openedFromQuery = useRef(false)
  useEffect(() => {
    // Slot injection may recreate `open` while the session store settles. The
    // URL hint is a one-shot navigation intent, so it must not reopen the
    // drawer on every render and churn the layout store.
    if (openedFromQuery.current) return
    if (typeof window !== 'undefined'
      && new URLSearchParams(window.location.search).get('surface') === 'workspace') {
      openedFromQuery.current = true
      openWorkspace()
    }
  }, [openWorkspace])
  return (
    <div className={css.root}>
      <Tooltip label={t('workspace.open')} side="bottom" delayMs={400}>
        <button
          type="button"
          className={css.button}
          aria-label={t('workspace.open')}
          onClick={openWorkspace}
        >
          <IconFolderOpenOutline16 />
        </button>
      </Tooltip>
      <Tooltip label={t('terminal.open')} side="bottom" delayMs={400}>
        <button
          type="button"
          className={css.button}
          aria-label={t('terminal.open')}
          onClick={openTerminal}
        >
          <IconTerminalOutline16 />
        </button>
      </Tooltip>
    </div>
  )
}
