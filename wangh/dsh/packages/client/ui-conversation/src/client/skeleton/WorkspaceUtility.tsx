import { IconFolderOpenOutline16, IconTerminalOutline16, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives'
import { dshEmbedded } from '@deepseek-ai/dsh-client-runtime/client'
import { useEffect, useRef } from 'react'
import type { PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type { ConversationHeaderActionOwnerProps } from '../contract/slots.ts'
import css from './WorkspaceUtility.module.css'

export type WorkspaceUtilityProps = PropsRuntime<'conversation.session.header.utilities'> &
  PropsLocale<'conversation'> &
  ConversationHeaderActionOwnerProps & { openWorkspace: () => void; openTerminal: () => void }

type UtilityPanel = 'workspace' | 'terminal'

export function embeddedUtilityPanel(
  event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
  parent: MessageEventSource,
  origin: string,
): UtilityPanel | null {
  if (event.origin !== origin || event.source !== parent || typeof event.data !== 'object' || event.data === null)
    return null
  const data = event.data as { type?: unknown; panel?: unknown }
  return data.type === 'wangh:dsh:open-panel' && (data.panel === 'workspace' || data.panel === 'terminal')
    ? data.panel
    : null
}

/** Opens the current workspace at right and the interactive Terminal below. */
export function WorkspaceUtility({ openWorkspace, openTerminal, t }: WorkspaceUtilityProps) {
  const openedFromQuery = useRef(false)
  const embedded = dshEmbedded()
  useEffect(() => {
    // Slot injection may recreate `open` while the session store settles. The
    // URL hint is a one-shot navigation intent, so it must not reopen the
    // drawer on every render and churn the layout store.
    if (embedded || openedFromQuery.current) return
    if (typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('surface') === 'workspace') {
      openedFromQuery.current = true
      openWorkspace()
    }
  }, [embedded, openWorkspace])
  useEffect(() => {
    if (!embedded || window.parent === window) return
    const parent = window.parent
    const handleMessage = (event: MessageEvent): void => {
      const panel = embeddedUtilityPanel(event, parent, window.location.origin)
      if (panel === 'workspace') openWorkspace()
      else if (panel === 'terminal') openTerminal()
    }
    window.addEventListener('message', handleMessage)
    return () => {
      window.removeEventListener('message', handleMessage)
    }
  }, [embedded, openTerminal, openWorkspace])
  if (embedded) return null
  return (
    <div className={css.actions}>
      <Tooltip label={t('tools.files')} side="bottom" delayMs={400}>
        <button type="button" className={css.button} aria-label={t('tools.files')} onClick={openWorkspace}>
          <IconFolderOpenOutline16 />
        </button>
      </Tooltip>
      <Tooltip label={t('terminal.open')} side="bottom" delayMs={400}>
        <button type="button" className={css.button} aria-label={t('terminal.open')} onClick={openTerminal}>
          <IconTerminalOutline16 />
        </button>
      </Tooltip>
    </div>
  )
}
