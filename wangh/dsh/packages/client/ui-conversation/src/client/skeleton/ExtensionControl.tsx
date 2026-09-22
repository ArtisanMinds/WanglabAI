/** Session capability switches and Work actions in the composer. */
import { useEffect, useRef, useState } from 'react'
import type { ToolEntry } from '@deepseek-ai/dsh-api-remotes/client'
import { dshInjectedSessionId } from '@deepseek-ai/dsh-client-runtime/client'
import {
  IconChevronDownOutline14, IconGoalOutline16, IconIntegrationsOutline16,
  IconSearchOutline16, IconMarketOutline16, IconAgentPresetOutline16, IconRefreshOutline16, Menu,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { MenuEntry } from '@deepseek-ai/dsh-client-ui-primitives'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import css from './ExtensionControl.module.css'

interface ExtensionControlInjected {
  openMarket?: () => void
  insertGoal: () => boolean
  listTools: (signal: AbortSignal) => Promise<readonly ToolEntry[]>
  selectTools: (tools: readonly string[], subagentsEnabled?: boolean) => Promise<readonly string[]>
}

type ExtensionControlProps = PropsRuntime<'conversation.input.left'> &
  PropsLocale<'conversation'> & InjectFace<ExtensionControlInjected>

/**
 * Independent delegation switches, Work actions, and Chat's search selection.
 * @param props - session, actions, and localized labels from the composer slot.
 * @returns the extension menu.
 */
export function ExtensionControl({
  sessionId, useSessions, listTools, selectTools, insertGoal, openMarket, t,
}: ExtensionControlProps) {
  const [hostSessionId, setHostSessionId] = useState(dshInjectedSessionId)
  const target = sessionId ?? hostSessionId
  const preset = useSessions(state => target === undefined ? undefined : state.byId[target]?.agentPreset)
  const chat = preset === 'minimal'
  const [open, setOpen] = useState(false)
  const [tools, setTools] = useState<readonly ToolEntry[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const request = useRef<AbortController | null>(null)

  useEffect(() => {
    const update = (): void => { setHostSessionId(dshInjectedSessionId()) }
    window.addEventListener('wangh:workspace-bound', update)
    return () => { window.removeEventListener('wangh:workspace-bound', update) }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    request.current = controller
    setOpen(false)
    setTools(null)
    setBusy(false)
    setError(null)
    return () => { controller.abort() }
  }, [target, preset, listTools])

  const toggleMenu = (): void => {
    setOpen(!open)
    const controller = request.current
    if (open || target === undefined || tools !== null || busy || controller === null) return
    setBusy(true)
    setError(null)
    void listTools(controller.signal).then((value) => {
      if (!controller.signal.aborted) setTools(value)
    }).catch((reason: unknown) => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason))
    }).finally(() => {
      if (!controller.signal.aborted) setBusy(false)
    })
  }

  const searchEnabled = tools?.some(tool => tool.name === 'web_search' && tool.enabled) ?? false
  const subagentsEnabled = tools?.some(tool => tool.group === 'subagents' && tool.enabled) ?? false
  const workflowEnabled = tools?.some(tool => tool.group === 'workflow' && tool.enabled) ?? false
  const toggleTools = async (group: 'search' | 'subagents' | 'workflow'): Promise<void> => {
    if (busy || tools === null) return
    const controller = request.current
    const wasEnabled = group === 'search' ? searchEnabled : group === 'workflow' ? workflowEnabled : subagentsEnabled
    const previous = tools
    const nextTools = tools.map(tool => ({ ...tool,
      enabled: (group === 'search' ? tool.name === 'web_search' : tool.group === group) ? !wasEnabled : tool.enabled,
    }))
    setTools(nextTools)
    setBusy(true)
    try {
      const enabledTools = nextTools.filter(tool => tool.enabled)
      const names = enabledTools.map(tool => tool.name)
      const selected = await (group === 'search' ? selectTools(names) : selectTools(names,
        enabledTools.some(tool => tool.group === 'subagents' || tool.group === 'workflow')))
      if (controller?.signal.aborted) return
      const enabled = new Set(selected)
      setTools(nextTools.map(tool => ({ ...tool, enabled: enabled.has(tool.name) })))
      setError(null)
    } catch (reason) {
      if (!controller?.signal.aborted) {
        setTools(previous)
        setError(reason instanceof Error ? reason.message : String(reason))
      }
    } finally {
      if (!controller?.signal.aborted) setBusy(false)
    }
  }

  const entries: MenuEntry[] = [
    ...(chat ? [{ id: 'search', label: t('capabilities.group.search'), icon: <IconSearchOutline16 size={14} />,
      toggle: true, disabled: busy || tools === null }] : []),
    ...(preset !== undefined && !chat ? [{ id: 'subagents', label: t('capabilities.group.agents'),
      icon: <IconAgentPresetOutline16 size={14} />, toggle: true,
      tooltip: t('capabilities.group.agents.hint'),
      disabled: busy || tools === null || !tools.some(tool => tool.group === 'subagents') }] : []),
    ...(preset !== undefined && !chat ? [{ id: 'workflow', label: t('capabilities.group.workflow'),
      icon: <IconRefreshOutline16 size={14} />, toggle: true,
      tooltip: t('capabilities.group.workflow.hint'),
      disabled: busy || tools === null || !tools.some(tool => tool.group === 'workflow') }] : []),
    ...(preset !== undefined && !chat ? [{ id: 'goal', label: t('capabilities.goal'), icon: <IconGoalOutline16 size={14} /> }] : []),
    ...(openMarket === undefined || chat || preset === undefined ? [] : [{ id: 'market', label: t('capabilities.market'), icon: <IconMarketOutline16 size={14} /> }]),
    ...(error === null ? [] : [{ id: 'error', label: error, disabled: true }]),
  ]

  return (
    <div className={css.controls}>
      {entries.length > 0 && <Menu open={open} onClose={() => { setOpen(false) }} items={entries}
        selectedIds={[...(searchEnabled && chat ? ['search'] : []), ...(subagentsEnabled ? ['subagents'] : []), ...(workflowEnabled ? ['workflow'] : [])]}
        onSelect={(id) => {
          if (id === 'search' || id === 'subagents' || id === 'workflow') void toggleTools(id)
          if (id === 'market') { setOpen(false); openMarket?.() }
          if (id === 'goal') {
            if (insertGoal()) setOpen(false)
            else setError(t('capabilities.skill.notReady'))
          }
        }} side="top" align="start" portal anchor={
          <button type="button" className={css.trigger} aria-label={t('capabilities.open')}
            aria-haspopup="menu" aria-expanded={open} onClick={toggleMenu}>
            <IconIntegrationsOutline16 />
            <span className={css.triggerLabel}>{t('capabilities.open')}</span>
            <IconChevronDownOutline14 className={css.chevron} />
          </button>
        } />}
    </div>
  )
}
