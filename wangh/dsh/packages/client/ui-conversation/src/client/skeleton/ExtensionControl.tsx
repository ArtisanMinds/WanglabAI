/** Session capability switches and Work actions in the composer. */
import { useEffect, useRef, useState } from 'react'
import type {} from '@deepseek-ai/dsh-agent-team/client'
import type { SessionSelectToolsRequest, SessionToolChoice } from '@deepseek-ai/dsh-api-remotes/client'
import { dshEmbeddedWebFetchDefault } from '@deepseek-ai/dsh-client-connection/embed'
import {
  IconChevronDownOutlineRegular, IconGoalOutlineRegular, IconPluginPinwheelOutlineRegular,
  IconSearchOutlineRegular, IconDatabaseOutlineRegular, IconImageOutlineRegular, IconMarketOutlineRegular,
  IconUsersOutlineRegular, IconWorkflowOutlineRegular, IconRefreshOutlineRegular, Menu, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { MenuEntry } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots/client'
import css from './ExtensionControl.module.css'

export interface ExtensionControlInjected {
  openMarket?: (skillId?: string) => void
  insertGoal: () => boolean
  listTools: (signal: AbortSignal) => Promise<readonly SessionToolChoice[]>
  selectTools: (tools: readonly string[], subagentsEnabled?: boolean,
    webToolOverrides?: SessionSelectToolsRequest['webToolOverrides']) => Promise<readonly string[]>
  selectTeamMode?: (enabled: boolean) => Promise<void>
}

type ExtensionControlProps = PropsRuntime<'conversation.input.left'> &
  PropsLocale<'conversation'> & InjectFace<ExtensionControlInjected>

/**
 * Combined web and image switches, delegation choices, and Work actions.
 * @param props - session, actions, and localized labels from the composer slot.
 * @returns the extension menu.
 */
export function ExtensionControl({
  sessionId, useSession, useSessions, useProjection, useInput, listTools, selectTools, selectTeamMode, insertGoal, openMarket, t,
}: ExtensionControlProps) {
  const target = sessionId
  const sessionBusy = useSession(state => state?.running === true || (state?.pendingSubmissions.length ?? 0) > 0)
  const inputBusy = useInput(state => state !== undefined &&
    (state.phase === 'adjudicating' || state.phase === 'submitting' || state.queue.length > 0))
  const mutationBlocked = sessionBusy || inputBusy
  const preset = useSessions(state => {
    const value = state.byId[target]?.projectionValues?.agentPreset
    return typeof value === 'string' ? value : undefined
  })
  const chat = preset === 'minimal'
  const explicitFetch = useProjection('enabledTools', selected => selected?.webToolOverrides?.fetch)
  const team = useProjection('agentTeam')
  const child = useSession(state => state.subagent !== null)
  const [open, setOpen] = useState(false)
  const [catalog, setTools] = useState<readonly SessionToolChoice[] | null>(null)
  const [modelFetchDefault, setModelFetchDefault] = useState(() => dshEmbeddedWebFetchDefault(target))
  const [localFetchOverride, setLocalFetchOverride] = useState<boolean | undefined>(undefined)
  const [busy, setBusy] = useState(false)
  const effectiveFetch = localFetchOverride ?? explicitFetch ?? modelFetchDefault
  const tools = catalog?.map(tool => !tool.required && (tool.name === 'web_fetch' || tool.name === 'web_search') && effectiveFetch !== undefined
    ? { ...tool, enabled: effectiveFetch }
    : tool) ?? null
  const [error, setError] = useState<string | null>(null)
  const request = useRef<AbortController | null>(null)

  useEffect(() => {
    const update = () => { setModelFetchDefault(dshEmbeddedWebFetchDefault(target)) }
    update()
    window.addEventListener('wangh:model-metadata', update)
    return () => { window.removeEventListener('wangh:model-metadata', update) }
  }, [target])
  useEffect(() => { setLocalFetchOverride(undefined) }, [target, explicitFetch])

  useEffect(() => {
    const controller = new AbortController()
    request.current = controller
    setOpen(false)
    setTools(null)
    setBusy(false)
    setError(null)
    return () => { controller.abort() }
  }, [target, preset, listTools])

  const loadTools = (): void => {
    const controller = request.current
    if (target === undefined || busy || controller === null) return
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

  const toggleMenu = (): void => {
    setOpen(!open)
    if (!open && tools === null) loadTools()
  }

  useEffect(() => {
    const onMessage = (event: MessageEvent): void => {
      if (event.origin !== window.location.origin || event.source !== window.parent
        || event.data?.type !== 'wangh:dsh:open-extensions'
        || event.data?.sessionId !== target) return
      setOpen(true)
      loadTools()
    }
    window.addEventListener('message', onMessage)
    return () => { window.removeEventListener('message', onMessage) }
  }, [target, catalog, busy, listTools])

  const searchEnabled = tools?.some(tool => tool.name === 'web_search' && tool.enabled) ?? false
  const professionalEnabled = tools?.some(tool => tool.name === 'web_research' && tool.enabled) ?? false
  const imageEnabled = tools?.some(tool => tool.name === 'generate_image' && tool.enabled) ?? false
  const subagentsEnabled = tools?.some(tool => tool.group === 'subagents' && tool.enabled) ?? false
  const workflowEnabled = tools?.some(tool => tool.group === 'workflow' && tool.enabled) ?? false
  const toggleTools = async (group: 'search' | 'professional' | 'image' | 'subagents' | 'workflow'): Promise<void> => {
    if (mutationBlocked || busy || tools === null) return
    const controller = request.current
    const toolName = group === 'search' ? 'web_search' : group === 'image' ? 'generate_image' : group === 'professional' ? 'web_research' : undefined
    const matches = (tool: SessionToolChoice): boolean => group === 'search'
      ? tool.name === 'web_search' || tool.name === 'web_fetch'
      : toolName === undefined ? tool.group === group : tool.name === toolName
    if (!tools.some(matches)) return
    const wasEnabled = tools.some(tool => matches(tool) && tool.enabled)
    const previous = tools
    const previousFetchOverride = localFetchOverride
    const nextTools = tools.map(tool => ({ ...tool,
      enabled: matches(tool) ? !wasEnabled : tool.enabled,
    }))
    setTools(nextTools)
    if (group === 'search') setLocalFetchOverride(!wasEnabled)
    setBusy(true)
    try {
      if (group === 'subagents' && !child && team !== undefined) await selectTeamMode?.(!wasEnabled)
      if (controller?.signal.aborted) return
      const enabledTools = nextTools.filter(tool => tool.enabled)
      const names = enabledTools.map(tool => tool.name)
      const selected = await (group === 'search' ? selectTools(names, undefined, { fetch: !wasEnabled })
        : toolName !== undefined ? selectTools(names) : selectTools(names,
        enabledTools.some(tool => tool.group === 'subagents' || tool.group === 'workflow')))
      if (controller?.signal.aborted) return
      const enabled = new Set(selected)
      setTools(nextTools.map(tool => ({ ...tool, enabled: enabled.has(tool.name) })))
      setError(null)
    } catch (reason) {
      if (!controller?.signal.aborted) {
        setTools(previous)
        if (group === 'search') setLocalFetchOverride(previousFetchOverride)
        setError(reason instanceof Error ? reason.message : String(reason))
      }
    } finally {
      if (!controller?.signal.aborted) setBusy(false)
    }
  }

  const hint = (description: string, available: boolean): string => {
    if (mutationBlocked) return t('capabilities.busy')
    if (busy) return t(tools === null ? 'capabilities.loading' : 'capabilities.saving')
    if (tools === null) return error ?? t('capabilities.loading')
    return available ? description : t('capabilities.unavailable')
  }
  const hasSearch = tools?.some(tool => tool.name === 'web_search' || tool.name === 'web_fetch') ?? false
  const hasProfessional = tools?.some(tool => tool.name === 'web_research') ?? false
  const hasImage = tools?.some(tool => tool.name === 'generate_image') ?? false
  const hasSubagents = tools?.some(tool => tool.group === 'subagents') ?? false
  const hasWorkflow = tools?.some(tool => tool.group === 'workflow') ?? false
  const disabled = mutationBlocked || busy || tools === null

  const entries: MenuEntry[] = [
    ...(chat ? [{ id: 'search', toggle: true, label: t('capabilities.group.search'), icon: <IconSearchOutlineRegular size={14} />,
      hint: hint(t('capabilities.group.search.hint'), hasSearch), disabled: disabled || !hasSearch }] : []),
    ...(preset !== undefined ? [{ id: 'professional', toggle: true, label: t('capabilities.group.professional'), icon: <IconDatabaseOutlineRegular size={14} />,
      info: { label: t('capabilities.group.professional.hint'), onSelect: () => { setOpen(false); openMarket?.('professional-search') } },
      hint: hint(t('capabilities.group.professional.hint'), hasProfessional), disabled: disabled || !hasProfessional }] : []),
    ...(preset !== undefined ? [{ id: 'image', toggle: true, label: t('capabilities.group.image'), icon: <IconImageOutlineRegular size={14} />,
      hint: hint(t('capabilities.group.image.hint'), hasImage), disabled: disabled || !hasImage }] : []),
    ...(preset !== undefined && !chat ? [{ id: 'subagents', toggle: true, label: t('capabilities.group.agents'),
      icon: <IconUsersOutlineRegular size={14} />,
      hint: hint(t('capabilities.group.agents.hint'), hasSubagents), disabled: disabled || !hasSubagents }] : []),
    ...(preset !== undefined && !chat ? [{ id: 'workflow', toggle: true, label: t('capabilities.group.workflow'),
      icon: <IconWorkflowOutlineRegular size={14} />,
      hint: hint(t('capabilities.group.workflow.hint'), hasWorkflow), disabled: disabled || !hasWorkflow }] : []),
    ...(preset !== undefined && !chat ? [{ id: 'goal', label: t('capabilities.goal'), hint: t('capabilities.goal.hint'), icon: <IconGoalOutlineRegular size={14} /> }] : []),
    ...(openMarket === undefined || preset === undefined ? [] : [{ id: 'market', label: t('capabilities.market'), icon: <IconMarketOutlineRegular size={14} /> }]),
    ...(error === null ? [] : [{ id: 'error', label: error, hint: error, disabled: true }]),
    ...(error === null || tools !== null ? [] : [{ id: 'retry', label: t('capabilities.retry'), disabled: busy, icon: <IconRefreshOutlineRegular size={14} /> }]),
  ]

  return (
    <div className={css.controls}>
      {entries.length > 0 && <Menu open={open} onClose={() => { setOpen(false) }} items={entries}
        selectedIds={[...(searchEnabled && chat ? ['search'] : []), ...(professionalEnabled ? ['professional'] : []), ...(imageEnabled ? ['image'] : []), ...(subagentsEnabled ? ['subagents'] : []), ...(workflowEnabled ? ['workflow'] : [])]}
        onSelect={(id) => {
          if (id === 'retry') loadTools()
          if (id === 'search' || id === 'professional' || id === 'image' || id === 'subagents' || id === 'workflow') void toggleTools(id)
          if (id === 'market') { setOpen(false); openMarket?.() }
          if (id === 'goal') {
            if (insertGoal()) setOpen(false)
            else setError(t('capabilities.skill.notReady'))
          }
        }} side="top" align="start" portal anchor={
          <Tooltip label={t('capabilities.hint')} disabled={open} portal side="top" maxWidth={260} delayMs={400}>
          <button type="button" className={css.trigger} aria-label={t('capabilities.open')} aria-busy={busy}
            aria-haspopup="menu" aria-expanded={open} onClick={toggleMenu}>
            <IconPluginPinwheelOutlineRegular />
            <span className={css.triggerLabel}>{t('capabilities.open')}</span>
            <IconChevronDownOutlineRegular className={css.chevron} />
          </button>
          </Tooltip>
        } />}
    </div>
  )
}
