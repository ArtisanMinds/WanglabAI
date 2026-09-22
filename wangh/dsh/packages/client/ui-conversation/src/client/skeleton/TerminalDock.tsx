import { lazy, Suspense, useEffect, useState } from 'react'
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

interface WorkspaceTerminals {
  key: string
  chatId: string
  tabs: readonly TerminalSlot[]
  active: TerminalSlot | null
}

/** Bottom-row terminal shell with four bounded PTY tabs in one user executor. */
export function TerminalDock({
  open, sessionId, useSessions, useWorkspaceBinding,
  createTerminal, connectTerminal, closeTerminal, closeDock, t,
}: TerminalDockSlotProps) {
  const binding = useWorkspaceBinding(state => state)
  const cwd = useSessions(state => sessionId === undefined ? undefined : state.byId[sessionId]?.cwd)
  const folderLabel = binding?.folderId == null ? undefined
    : binding.label ?? binding.folders.find(folder => folder.id === binding.folderId)?.name
  const chatId = binding?.chatId ?? sessionId ?? null
  const workspaceKey = chatId === null ? null : JSON.stringify([chatId, binding?.root ?? cwd ?? ''])
  const [workspaces, setWorkspaces] = useState<readonly WorkspaceTerminals[]>([])
  const current = workspaces.find(workspace => workspace.key === workspaceKey)
  const terminalCount = workspaces.reduce((count, workspace) => count + workspace.tabs.length, 0)
  const nextSlot = terminalCount >= TERMINAL_SLOTS.length
    ? undefined
    : TERMINAL_SLOTS.find(slot => !current?.tabs.includes(slot))

  useEffect(() => {
    if (!open || workspaceKey === null || chatId === null) return
    setWorkspaces((previous) => {
      const index = previous.findIndex(workspace => workspace.key === workspaceKey)
      const existing = index < 0 ? undefined : previous[index]
      const next: WorkspaceTerminals = existing === undefined
        ? { key: workspaceKey, chatId, tabs: [0], active: 0 }
        : {
          ...existing,
          ...(existing.tabs.length === 0 ? { tabs: [0], active: 0 } : {}),
        }
      if (index >= 0) {
        return [...previous.slice(0, index), ...previous.slice(index + 1), next]
      }
      let used = previous.reduce((count, workspace) => count + workspace.tabs.length, 0)
      let first = 0
      while (used >= TERMINAL_SLOTS.length && first < previous.length) {
        used -= previous[first]?.tabs.length ?? 0
        first += 1
      }
      return [...previous.slice(first), next]
    })
  }, [open, workspaceKey, chatId])

  const addTab = (): void => {
    if (workspaceKey === null) return
    setWorkspaces((previous) => {
      if (previous.reduce((count, workspace) => count + workspace.tabs.length, 0)
        >= TERMINAL_SLOTS.length) return previous
      return previous.map((workspace) => {
        if (workspace.key !== workspaceKey) return workspace
        const slot = TERMINAL_SLOTS.find(candidate => !workspace.tabs.includes(candidate))
        return slot === undefined
          ? workspace
          : { ...workspace, tabs: [...workspace.tabs, slot], active: slot }
      })
    })
  }

  const closeTab = (slot: TerminalSlot): void => {
    if (workspaceKey === null || current === undefined) return
    const closingLast = current.tabs.length === 1
    setWorkspaces(previous => previous.flatMap((workspace) => {
      if (workspace.key !== workspaceKey) return [workspace]
      const index = workspace.tabs.indexOf(slot)
      const tabs = workspace.tabs.filter(candidate => candidate !== slot)
      if (tabs.length === 0) return []
      const active = workspace.active === slot
        ? tabs[Math.min(index, tabs.length - 1)] ?? null
        : workspace.active
      return [{ ...workspace, tabs, active }]
    }))
    if (closingLast) closeDock()
  }

  const selectTab = (slot: TerminalSlot): void => {
    if (workspaceKey === null) return
    setWorkspaces(previous => previous.map(workspace => workspace.key === workspaceKey
      ? { ...workspace, active: slot }
      : workspace))
  }

  return (
    <section
      className={css.root}
      aria-label={t('terminal.title')}
      aria-hidden={!open}
      data-terminal-dock=""
    >
      <header className={css.header}>
        <div className={css.tabs} role="tablist" aria-label={t('terminal.title')}>
          {current?.tabs.map((slot) => {
            const selected = slot === current.active
            const tabLabel = t('terminal.tab', { n: slot + 1 })
            const panelId = `terminal-panel-${encodeURIComponent(current.key)}-${String(slot)}`
            return (
              <div key={slot} className={css.tab} data-active={selected || undefined}>
                <button
                  type="button"
                  className={css.tabSelect}
                  role="tab"
                  aria-selected={selected}
                  aria-controls={panelId}
                  onClick={() => { selectTab(slot) }}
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
        {folderLabel !== undefined && <span className={css.folder} title={folderLabel}>{folderLabel}</span>}
        <Tooltip label={t('terminal.close')} side="top" delayMs={400}>
          <button
            type="button"
            className={css.action}
            aria-label={t('terminal.close')}
            onClick={() => {
              setWorkspaces(previous => previous.filter(workspace => workspace.key !== workspaceKey))
              closeDock()
            }}
          >
            <IconCloseOutline16 />
          </button>
        </Tooltip>
      </header>
      <div className={css.body}>
        <Suspense fallback={<div className={css.loading}>{t('terminal.connecting')}</div>}>
          {workspaces.flatMap(workspace => workspace.tabs.map((slot) => {
            const panelId = `terminal-panel-${encodeURIComponent(workspace.key)}-${String(slot)}`
            return (
              <TerminalPanel
                key={`${workspace.key}:${String(slot)}`}
                id={panelId}
                chatId={workspace.chatId}
                slot={slot}
                active={open && workspace.key === workspaceKey && slot === workspace.active}
                createTerminal={createTerminal}
                connectTerminal={connectTerminal}
                closeTerminal={closeTerminal}
                t={t}
              />
            )
          }))}
        </Suspense>
      </div>
    </section>
  )
}
