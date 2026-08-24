import { lazy, Suspense, useRef, useState } from 'react'
import {
  IconCloseOutline16, IconPlusOutline16, IconTerminalOutline16, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { TerminalDockSlotProps, TerminalSlot } from '../contract/slots.ts'
import css from './TerminalDock.module.css'

const TerminalPanel = lazy(async () => {
  const module = await import('./TerminalPanel.tsx')
  return { default: module.TerminalPanel }
})

const TERMINAL_SLOTS = [0, 1, 2, 3] as const satisfies readonly TerminalSlot[]

/** Bottom-row terminal shell with four bounded PTY tabs in one user executor. */
export function TerminalDock({
  sessionId, createTerminal, connectTerminal, closeTerminal, closeDock, t,
}: TerminalDockSlotProps) {
  const [tabs, setTabs] = useState<readonly TerminalSlot[]>([0])
  const tabsRef = useRef<readonly TerminalSlot[]>([0])
  const [active, setActive] = useState<TerminalSlot>(0)
  const nextSlot = TERMINAL_SLOTS.find(slot => !tabs.includes(slot))
  const addTab = (): void => {
    const current = tabsRef.current
    const slot = TERMINAL_SLOTS.find(candidate => !current.includes(candidate))
    if (slot === undefined) return
    const next = [...current, slot] as readonly TerminalSlot[]
    tabsRef.current = next
    setTabs(next)
    setActive(slot)
  }

  const closeTab = (slot: TerminalSlot): void => {
    if (tabs.length === 1) {
      closeDock()
      return
    }
    const index = tabs.indexOf(slot)
    const remaining = tabs.filter(candidate => candidate !== slot)
    tabsRef.current = remaining
    setTabs(remaining)
    if (active === slot) {
      // tabs.length > 1 guarantees that the indexed remaining neighbor exists.
      setActive(remaining[Math.min(index, remaining.length - 1)] as TerminalSlot)
    }
  }

  return (
    <section className={css.root} aria-label={t('terminal.title')} data-terminal-dock="">
      <header className={css.header}>
        <div className={css.tabs} role="tablist" aria-label={t('terminal.title')}>
          {tabs.map((slot) => {
            const selected = slot === active
            const tabLabel = t('terminal.tab', { n: slot + 1 })
            return (
              <div key={slot} className={css.tab} data-active={selected || undefined}>
                <button
                  type="button"
                  className={css.tabSelect}
                  role="tab"
                  aria-selected={selected}
                  aria-controls={`terminal-panel-${String(sessionId)}-${String(slot)}`}
                  onClick={() => { setActive(slot) }}
                >
                  <IconTerminalOutline16 className={css.icon} />
                  <span>{tabLabel}</span>
                </button>
                <Tooltip label={t('terminal.closeTab', { n: slot + 1 })} side="top" delayMs={400}>
                  <button
                    type="button"
                    className={css.tabClose}
                    aria-label={t('terminal.closeTab', { n: slot + 1 })}
                    onClick={() => { closeTab(slot) }}
                  >
                    <IconCloseOutline16 size={12} />
                  </button>
                </Tooltip>
              </div>
            )
          })}
        </div>
        <Tooltip
          label={nextSlot === undefined ? t('terminal.maxTabs') : t('terminal.newTab')}
          side="top"
          delayMs={400}
        >
          <button
            type="button"
            className={css.action}
            aria-label={nextSlot === undefined ? t('terminal.maxTabs') : t('terminal.newTab')}
            disabled={nextSlot === undefined}
            onClick={addTab}
          >
            <IconPlusOutline16 />
          </button>
        </Tooltip>
        <span className={css.spacer} />
        <Tooltip label={t('terminal.close')} side="top" delayMs={400}>
          <button
            type="button"
            className={css.action}
            aria-label={t('terminal.close')}
            onClick={closeDock}
          >
            <IconCloseOutline16 />
          </button>
        </Tooltip>
      </header>
      <div className={css.body}>
        <Suspense fallback={<div className={css.loading}>{t('terminal.connecting')}</div>}>
          {tabs.map(slot => (
            <TerminalPanel
              key={`${String(sessionId)}:${String(slot)}`}
              id={`terminal-panel-${String(sessionId)}-${String(slot)}`}
              slot={slot}
              active={slot === active}
              createTerminal={createTerminal}
              connectTerminal={connectTerminal}
              closeTerminal={closeTerminal}
              t={t}
            />
          ))}
        </Suspense>
      </div>
    </section>
  )
}
