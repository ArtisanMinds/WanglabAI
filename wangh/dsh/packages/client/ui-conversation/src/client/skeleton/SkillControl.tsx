import { useLayoutEffect, useRef, useState } from 'react'
import type { SkillEntry } from '@deepseek-ai/dsh-api-remotes/client'
import {
  IconChevronDownOutline14, IconSkillOutline16, Menu,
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

interface SkillControlState {
  status: 'idle' | 'loading' | 'ready' | 'error'
  skills: readonly SkillEntry[]
  error: string | null
}

interface SkillControlLifecycle {
  generation: number
  listAbort: AbortController | null
}

const INITIAL: SkillControlState = { status: 'idle', skills: [], error: null }
const ENABLE_ALL = '__enable_all__'
const DISABLE_ALL = '__disable_all__'

/** Choose installed Skills for a blank session; the Host enforces and persists the result. */
export function SkillControl({ sessionId, session, listSkills, selectSkills, t }: SkillControlProps) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [state, setState] = useState<SkillControlState>(INITIAL)
  const lifecycle = useRef<SkillControlLifecycle>({ generation: 0, listAbort: null })

  useLayoutEffect(() => {
    lifecycle.current.generation += 1
    setOpen(false)
    setBusy(false)
    setState(INITIAL)
    return () => {
      lifecycle.current.generation += 1
      lifecycle.current.listAbort?.abort()
      lifecycle.current.listAbort = null
    }
  }, [sessionId])

  if (!session.blank) return null

  const load = (): void => {
    if (state.status === 'loading' || state.status === 'ready') return
    const abort = new AbortController()
    const generation = lifecycle.current.generation
    lifecycle.current.listAbort = abort
    setState({ status: 'loading', skills: state.skills, error: null })
    void listSkills(abort.signal).then(
      (skills) => {
        if (lifecycle.current.generation !== generation) return
        lifecycle.current.listAbort = null
        setState({ status: 'ready', skills, error: null })
      },
      (reason: unknown) => {
        if (lifecycle.current.generation !== generation) return
        lifecycle.current.listAbort = null
        setState({ status: 'error', skills: [], error: reason instanceof Error ? reason.message : String(reason) })
      },
    )
  }

  const enabled = state.skills.filter(skill => skill.enabled).map(skill => skill.name)
  const applySelection = async (names: readonly string[]): Promise<void> => {
    if (busy) return
    const generation = lifecycle.current.generation
    setBusy(true)
    try {
      const selected = new Set(await selectSkills(names))
      if (lifecycle.current.generation !== generation) return
      setState(current => ({
        status: 'ready',
        error: null,
        skills: current.skills.map(skill => ({ ...skill, enabled: selected.has(skill.name) })),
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

  const entries: MenuEntry[] = state.status === 'loading'
    ? [{ id: '__loading__', label: t('skills.loading'), disabled: true }]
    : state.status === 'error'
      ? [{ id: '__error__', label: state.error ?? t('skills.error'), disabled: true }]
      : state.skills.length === 0
        ? [{ id: '__empty__', label: t('skills.empty'), disabled: true }]
        : [
          { type: 'label', id: '__title__', text: t('skills.title') },
          ...state.skills.map(skill => ({
            id: skill.name,
            label: (
              <span className={css.item}>
                <span className={css.itemName}>{skill.name}</span>
                <span className={css.itemDescription}>{skill.description}</span>
              </span>
            ),
            disabled: busy,
          })),
        ]
  const footer: MenuEntry[] = state.skills.length === 0 ? [] : [
    { id: ENABLE_ALL, label: t('skills.enableAll'), disabled: busy || enabled.length === state.skills.length },
    { id: DISABLE_ALL, label: t('skills.disableAll'), disabled: busy || enabled.length === 0 },
  ]
  const count = state.status === 'ready' ? t('skills.count', { enabled: enabled.length, total: state.skills.length }) : t('skills.open')

  return (
    <Menu
      open={open}
      onClose={() => { setOpen(false) }}
      items={entries}
      footer={footer}
      selectedIds={enabled}
      onSelect={(id) => {
        if (id === ENABLE_ALL) void applySelection(state.skills.map(skill => skill.name))
        else if (id === DISABLE_ALL) void applySelection([])
        else {
          const selected = new Set(enabled)
          if (selected.has(id)) selected.delete(id)
          else selected.add(id)
          void applySelection(state.skills.filter(skill => selected.has(skill.name)).map(skill => skill.name))
        }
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
          title={state.error ?? t('skills.hint')}
          onClick={() => {
            const next = !open
            setOpen(next)
            if (next) load()
          }}
        >
          <IconSkillOutline16 />
          <span className={css.triggerLabel}>{count}</span>
          <IconChevronDownOutline14 className={css.chevron} />
        </button>
      )}
    />
  )
}
