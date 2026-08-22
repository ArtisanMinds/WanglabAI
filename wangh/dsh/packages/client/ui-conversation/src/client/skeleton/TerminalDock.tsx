import { lazy, Suspense } from 'react'
import {
  IconCloseOutline16, IconTerminalOutline16, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { TerminalDockSlotProps } from '../contract/slots.ts'
import css from './TerminalDock.module.css'

const TerminalPanel = lazy(async () => {
  const module = await import('./TerminalPanel.tsx')
  return { default: module.TerminalPanel }
})

/** Bottom-row terminal shell; the expensive xterm implementation loads on demand. */
export function TerminalDock({
  sessionId, createTerminal, connectTerminal, closeTerminal, closeDock, t,
}: TerminalDockSlotProps) {
  return (
    <section className={css.root} aria-label={t('terminal.title')} data-terminal-dock="">
      <header className={css.header}>
        <IconTerminalOutline16 className={css.icon} />
        <span className={css.title}>{t('terminal.title')}</span>
        <Tooltip label={t('terminal.close')} side="top" delayMs={400}>
          <button
            type="button"
            className={css.close}
            aria-label={t('terminal.close')}
            onClick={closeDock}
          >
            <IconCloseOutline16 />
          </button>
        </Tooltip>
      </header>
      <div className={css.body}>
        <Suspense fallback={<div className={css.loading}>{t('terminal.connecting')}</div>}>
          <TerminalPanel
            key={sessionId}
            createTerminal={createTerminal}
            connectTerminal={connectTerminal}
            closeTerminal={closeTerminal}
            t={t}
          />
        </Suspense>
      </div>
    </section>
  )
}
