import { useEffect, useRef, useState } from 'react'
import type { SkillEntry } from '@deepseek-ai/dsh-api-remotes/client'
import {
  IconCheckOutline16, IconChevronDownOutline14,
  IconCloseOutline16, IconSkillOutline16, Menu,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { MenuEntry } from '@deepseek-ai/dsh-client-ui-primitives'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import css from './SkillControl.module.css'

interface SkillControlInjected {
  listSkills: (signal: AbortSignal) => Promise<readonly SkillEntry[]>
  selectSkills: (skills: readonly string[]) => Promise<readonly string[]>
}

type SkillControlProps = PropsRuntime<'conversation.input.left'>
  & PropsLocale<'conversation'>
  & InjectFace<SkillControlInjected>

interface CapabilityState {
  status: 'idle' | 'loading' | 'ready' | 'error'
  skills: readonly SkillEntry[]
  error: string | null
}

const INITIAL: CapabilityState = { status: 'idle', skills: [], error: null }

type SkillMode = 'chat' | 'work' | 'custom'

function skillMode(agentPreset: string | undefined): SkillMode | undefined {
  if (agentPreset === 'minimal') return 'chat'
  if (agentPreset === 'standard') return 'work'
  return agentPreset === undefined ? undefined : 'custom'
}

export function SkillControl({
  sessionId, useSessions, listSkills, selectSkills, t,
}: SkillControlProps) {
  const agentPreset = useSessions(state => state.byId[sessionId]?.agentPreset)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [state, setState] = useState<CapabilityState>(INITIAL)
  const lifecycle = useRef({ generation: 0, abort: null as AbortController | null })
  const mode = skillMode(agentPreset)
  const modeLabel = mode === undefined ? undefined : t(`capabilities.mode.${mode}`)
  const modeHint = mode === undefined
    ? t('capabilities.hint')
    : t(`capabilities.mode.${mode}.hint`)

  useEffect(() => {
    lifecycle.current.generation += 1
    setOpen(false)
    setBusy(false)
    setState(INITIAL)
    return () => {
      lifecycle.current.generation += 1
      lifecycle.current.abort?.abort()
      lifecycle.current.abort = null
    }
  }, [sessionId, agentPreset])

  const load = (): void => {
    if (state.status === 'loading' || state.status === 'ready') return
    const abort = new AbortController()
    const generation = lifecycle.current.generation
    lifecycle.current.abort = abort
    setState(current => ({ ...current, status: 'loading', error: null }))
    void listSkills(abort.signal).then(
      (skills) => {
        if (lifecycle.current.generation !== generation) return
        lifecycle.current.abort = null
        setState({ status: 'ready', skills, error: null })
      },
      (reason: unknown) => {
        if (lifecycle.current.generation !== generation) return
        lifecycle.current.abort = null
        setState({
          status: 'error', skills: [],
          error: reason instanceof Error ? reason.message : String(reason),
        })
      },
    )
  }

  const applySelection = async (skills: readonly string[]): Promise<void> => {
    if (busy) return
    const generation = lifecycle.current.generation
    setBusy(true)
    try {
      const selectedSkills = await selectSkills(skills)
      if (lifecycle.current.generation !== generation) return
      const selected = new Set(selectedSkills)
      setState(current => ({
        ...current,
        status: 'ready',
        error: null,
        skills: current.skills.map(item => ({ ...item, enabled: selected.has(item.name) })),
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
  const selectedIds = enabledSkills.map(item => item.name)
  const total = state.skills.length
  const item = (value: SkillEntry): MenuEntry => ({
    id: value.name,
    icon: <IconSkillOutline16 size={14} />,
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
          ...(mode === undefined
            ? []
            : [{ type: 'label' as const, id: '__mode__', text: t(`capabilities.mode.${mode}.summary`) }]),
          ...state.skills.map(item),
        ]
  const footer: MenuEntry[] = total === 0 ? [] : [
    {
      id: '__enable_all__',
      label: t('capabilities.enableAll'),
      icon: <IconCheckOutline16 size={14} />,
      disabled: busy || enabledSkills.length === total,
    },
    {
      id: '__disable_all__',
      label: t('capabilities.disableAll'),
      icon: <IconCloseOutline16 size={14} />,
      disabled: busy || enabledSkills.length === 0,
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
          void applySelection(enable ? state.skills.map(item => item.name) : [])
          return
        }
        const names = new Set(enabledSkills.map(value => value.name))
        if (names.has(id)) names.delete(id)
        else names.add(id)
        void applySelection(state.skills.filter(value => names.has(value.name)).map(value => value.name))
      }}
      side="top"
      align="start"
      portal
      anchor={(
        <button
          type="button"
          className={css.trigger}
          aria-label={t('capabilities.open')}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-busy={busy || state.status === 'loading'}
          title={state.error ?? modeHint}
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
          {modeLabel !== undefined && <span className={css.modeLabel}>· {modeLabel}</span>}
          <IconChevronDownOutline14 className={css.chevron} />
        </button>
      )}
    />
  )
}
