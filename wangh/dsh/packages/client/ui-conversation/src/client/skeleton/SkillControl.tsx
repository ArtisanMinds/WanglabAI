import { useLayoutEffect, useRef, useState } from 'react'
import type { SkillEntry, ToolEntry } from '@deepseek-ai/dsh-api-remotes/client'
import {
  IconApiOutline14, IconCheckOutline16, IconChevronDownOutline14,
  IconCloseOutline16, IconSkillOutline16, Menu,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { MenuEntry } from '@deepseek-ai/dsh-client-ui-primitives'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import css from './SkillControl.module.css'

interface CapabilityControlInjected {
  listSkills: (signal: AbortSignal) => Promise<readonly SkillEntry[]>
  selectSkills: (skills: readonly string[]) => Promise<readonly string[]>
  listTools: (signal: AbortSignal) => Promise<readonly ToolEntry[]>
  selectTools: (tools: readonly string[]) => Promise<readonly string[]>
}

type CapabilityControlProps = PropsRuntime<'conversation.input.left'>
  & PropsLocale<'conversation'>
  & InjectFace<CapabilityControlInjected>

interface CapabilityState {
  status: 'idle' | 'loading' | 'ready' | 'error'
  skills: readonly SkillEntry[]
  tools: readonly ToolEntry[]
  error: string | null
}

interface CapabilitySelection {
  skills?: readonly string[]
  tools?: readonly string[]
}

const INITIAL: CapabilityState = { status: 'idle', skills: [], tools: [], error: null }

export function SkillControl({
  sessionId, listSkills, selectSkills, listTools, selectTools, t,
}: CapabilityControlProps) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [state, setState] = useState<CapabilityState>(INITIAL)
  const lifecycle = useRef({ generation: 0, abort: null as AbortController | null })

  useLayoutEffect(() => {
    lifecycle.current.generation += 1
    setOpen(false)
    setBusy(false)
    setState(INITIAL)
    return () => {
      lifecycle.current.generation += 1
      lifecycle.current.abort?.abort()
      lifecycle.current.abort = null
    }
  }, [sessionId])

  const load = (): void => {
    if (state.status === 'loading' || state.status === 'ready') return
    const abort = new AbortController()
    const generation = lifecycle.current.generation
    lifecycle.current.abort = abort
    setState(current => ({ ...current, status: 'loading', error: null }))
    void Promise.all([listSkills(abort.signal), listTools(abort.signal)]).then(
      ([skills, tools]) => {
        if (lifecycle.current.generation !== generation) return
        lifecycle.current.abort = null
        setState({ status: 'ready', skills, tools, error: null })
      },
      (reason: unknown) => {
        if (lifecycle.current.generation !== generation) return
        lifecycle.current.abort = null
        setState({
          status: 'error', skills: [], tools: [],
          error: reason instanceof Error ? reason.message : String(reason),
        })
      },
    )
  }

  const applySelection = async ({ skills, tools }: CapabilitySelection): Promise<void> => {
    if (busy) return
    const generation = lifecycle.current.generation
    setBusy(true)
    try {
      const [selectedSkills, selectedTools] = await Promise.all([
        skills === undefined ? undefined : selectSkills(skills),
        tools === undefined ? undefined : selectTools(tools),
      ])
      if (lifecycle.current.generation !== generation) return
      const skillNames = selectedSkills === undefined ? undefined : new Set(selectedSkills)
      const toolNames = selectedTools === undefined ? undefined : new Set(selectedTools)
      setState(current => ({
        ...current,
        status: 'ready',
        error: null,
        skills: skillNames === undefined
          ? current.skills
          : current.skills.map(item => ({ ...item, enabled: skillNames.has(item.name) })),
        tools: toolNames === undefined
          ? current.tools
          : current.tools.map(item => ({ ...item, enabled: toolNames.has(item.name) })),
      }))
    } catch (reason) {
      if (lifecycle.current.generation !== generation) return
      setState(current => ({
        ...current,
        status: 'error',
        error: reason instanceof Error ? reason.message : String(reason),
      }))
    } finally {
      if (lifecycle.current.generation === generation) setBusy(false)
    }
  }

  const enabledSkills = state.skills.filter(item => item.enabled)
  const enabledTools = state.tools.filter(item => item.enabled)
  const selectedIds = [
    ...enabledSkills.map(item => `skill:${item.name}`),
    ...enabledTools.map(item => `tool:${item.name}`),
  ]
  const total = state.skills.length + state.tools.length
  const enabled = enabledSkills.length + enabledTools.length
  const item = (domain: 'skill' | 'tool', value: SkillEntry | ToolEntry): MenuEntry => ({
    id: `${domain}:${value.name}`,
    icon: domain === 'skill'
      ? <IconSkillOutline16 size={14} />
      : <IconApiOutline14 size={14} />,
    label: (
      <span className={css.item}>
        <span className={css.itemName}>{value.name}</span>
        <span className={css.itemDescription}>{value.description}</span>
      </span>
    ),
    disabled: busy,
  })
  const entries: MenuEntry[] = state.status === 'loading'
    ? [{ id: '__loading__', label: t('capabilities.loading'), disabled: true }]
    : state.status === 'error'
      ? [{ id: '__error__', label: state.error ?? t('capabilities.error'), disabled: true }]
      : total === 0
        ? [{ id: '__empty__', label: t('capabilities.empty'), disabled: true }]
        : [
          ...(state.skills.length === 0
            ? []
            : [{ type: 'label' as const, id: '__skills__', text: t('capabilities.skills') },
              ...state.skills.map(value => item('skill', value))]),
          ...(state.tools.length === 0
            ? []
            : [{ type: 'label' as const, id: '__tools__', text: t('capabilities.tools') },
              ...state.tools.map(value => item('tool', value))]),
        ]
  const footer: MenuEntry[] = total === 0 ? [] : [
    {
      id: '__enable_all__',
      label: t('capabilities.enableAll'),
      icon: <IconCheckOutline16 size={14} />,
      disabled: busy || enabled === total,
    },
    {
      id: '__disable_all__',
      label: t('capabilities.disableAll'),
      icon: <IconCloseOutline16 size={14} />,
      disabled: busy || enabled === 0,
    },
  ]
  return (
    <Menu
      open={open}
      onClose={() => { setOpen(false) }}
      items={entries}
      footer={footer}
      selectedIds={selectedIds}
      onSelect={(id) => {
        if (id === '__enable_all__' || id === '__disable_all__') {
          const enable = id === '__enable_all__'
          void applySelection({
            skills: enable ? state.skills.map(item => item.name) : [],
            tools: enable ? state.tools.map(item => item.name) : [],
          })
          return
        }
        const separator = id.indexOf(':')
        if (separator < 1) return
        const domain = id.slice(0, separator)
        const name = id.slice(separator + 1)
        if (domain !== 'skill' && domain !== 'tool') return
        const catalog = domain === 'skill' ? state.skills : state.tools
        const names = new Set(catalog.filter(value => value.enabled).map(value => value.name))
        if (names.has(name)) names.delete(name)
        else names.add(name)
        const selected = catalog.filter(value => names.has(value.name)).map(value => value.name)
        void applySelection(domain === 'skill' ? { skills: selected } : { tools: selected })
      }}
      side="top"
      align="start"
      portal
      anchor={(
        <button
          type="button"
          className={css.trigger}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-busy={busy || state.status === 'loading'}
          title={state.error ?? t('capabilities.hint')}
          onClick={() => {
            const next = !open
            setOpen(next)
            if (next) load()
          }}
        >
          <IconSkillOutline16 />
          <span className={css.triggerLabel}>
            {t('capabilities.open')}
          </span>
          <IconChevronDownOutline14 className={css.chevron} />
        </button>
      )}
    />
  )
}
