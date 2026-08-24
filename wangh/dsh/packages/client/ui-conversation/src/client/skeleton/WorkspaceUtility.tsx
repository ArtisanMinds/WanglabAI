import {
  IconFolderOpenOutline16, IconPanelLeftOutline16, IconTerminalOutline16, Menu, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import { useEffect, useRef, useState } from 'react'
import type { PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type { ConversationHeaderActionOwnerProps } from '../contract/slots.ts'
import css from './WorkspaceUtility.module.css'

export type WorkspaceUtilityProps =
  PropsRuntime<'conversation.session.header.utilities'>
  & PropsLocale<'conversation'>
  & ConversationHeaderActionOwnerProps
  & { openWorkspace: () => void; openTerminal: () => void }

/** Opens the real file and Terminal surfaces from one compact tool menu. */
export function WorkspaceUtility({ openWorkspace, openTerminal, t }: WorkspaceUtilityProps) {
  const [open, setOpen] = useState(false)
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
    <Menu
      open={open}
      align="end"
      portal
      compact
      items={[
        { id: 'files', label: t('tools.files'), icon: <IconFolderOpenOutline16 /> },
        { id: 'terminal', label: t('terminal.title'), icon: <IconTerminalOutline16 /> },
      ]}
      onClose={() => { setOpen(false) }}
      onSelect={(id) => {
        setOpen(false)
        if (id === 'files') openWorkspace()
        else if (id === 'terminal') openTerminal()
      }}
      anchor={(
        <Tooltip label={t('tools.open')} side="bottom" delayMs={400}>
          <button
            type="button"
            className={css.button}
            aria-label={t('tools.open')}
            aria-haspopup="menu"
            aria-expanded={open}
            onClick={() => { setOpen(value => !value) }}
          >
            <IconPanelLeftOutline16 className={css.panelIcon} />
          </button>
        </Tooltip>
      )}
    />
  )
}
