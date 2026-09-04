import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { SkillEntry, ToolEntry } from '@deepseek-ai/dsh-api-remotes/client'
import {
  IconAgentPresetOutline16,
  IconCheckOutline16,
  IconChevronDownOutline14,
  IconCloseOutline16,
  IconCodeOutline16,
  IconCordisPluginOutline14,
  IconImageOutline16,
  IconIntegrationsOutline16,
  IconLinkOutline14,
  IconListPenOutline16,
  IconQuestionOutline14,
  IconSearchOutline16,
  IconSkillOutline16,
  IconTerminalOutline16,
  Menu,
} from '@deepseek-ai/dsh-client-ui-primitives'
import { dshInjectedSessionId } from '@deepseek-ai/dsh-client-runtime/client'
import type { MenuEntry } from '@deepseek-ai/dsh-client-ui-primitives'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import css from './SkillControl.module.css'

interface SkillControlInjected {
  listSkills: (signal: AbortSignal) => Promise<readonly SkillEntry[]>
  selectSkills: (skills: readonly string[]) => Promise<readonly string[]>
  listTools: (signal: AbortSignal) => Promise<readonly ToolEntry[]>
  selectTools: (tools: readonly string[]) => Promise<readonly string[]>
}

type SkillControlProps = PropsRuntime<'conversation.input.left'> &
  PropsLocale<'conversation'> &
  InjectFace<SkillControlInjected>

interface CapabilityState {
  status: 'idle' | 'loading' | 'ready'
  skills: readonly SkillEntry[]
  tools: readonly ToolEntry[]
  error: string | null
}

const INITIAL: CapabilityState = { status: 'idle', skills: [], tools: [], error: null }

type SkillMode = 'chat' | 'work' | 'custom'
type ToolGroupId = 'search' | 'fetch' | 'code' | 'jobs' | 'agents' | 'workflow'

// Shell and file reading are implicit in every WangH session. Optional
// capabilities stay visible in the native Extensions menu.
const CORE_TOOL_NAMES = new Set([
  'bash', 'read', 'read_image', 'glob', 'grep', 'skill', 'exit_plan_mode',
])

interface ToolGroup {
  id: string
  label: string
  description: string
  icon: ReactNode
  tools: readonly ToolEntry[]
}

const TOOL_GROUPS: readonly {
  id: ToolGroupId
  names: ReadonlySet<string>
  icon: ReactNode
}[] = [
  {
    id: 'search',
    names: new Set(['web_search']),
    icon: <IconSearchOutline16 size={14} />,
  },
  {
    id: 'fetch',
    names: new Set(['web_fetch']),
    icon: <IconLinkOutline14 size={14} />,
  },
  {
    id: 'code',
    names: new Set(['write', 'edit', 'str_replace_editor', 'lsp']),
    icon: <IconCodeOutline16 size={14} />,
  },
  {
    id: 'jobs',
    names: new Set(['job_output', 'job_list', 'job_kill']),
    icon: <IconTerminalOutline16 size={14} />,
  },
  {
    id: 'agents',
    names: new Set(['subagent', 'subagent_fork', 'send_message', 'interrupt_agent', 'list_agents']),
    icon: <IconAgentPresetOutline16 size={14} />,
  },
  {
    id: 'workflow',
    names: new Set(['workflow', 'ralph', 'todo_write', 'get_goal', 'create_goal', 'update_goal']),
    icon: <IconSkillOutline16 size={14} />,
  },
]

function skillMode(agentPreset: string | undefined): SkillMode | undefined {
  if (agentPreset === 'minimal') return 'chat'
  if (agentPreset === 'standard') return 'work'
  return agentPreset === undefined ? undefined : 'custom'
}

function toolGroups(
  mode: SkillMode | undefined,
  tools: readonly ToolEntry[],
  t: SkillControlProps['t'],
): readonly ToolGroup[] {
  const visibleGroups =
    mode === 'chat'
      ? new Set<ToolGroupId>(['search', 'fetch', 'code'])
      : new Set<ToolGroupId>(['search', 'fetch', 'code', 'jobs', 'agents', 'workflow'])
  const groups = TOOL_GROUPS.flatMap((group): ToolGroup[] => {
    if (!visibleGroups.has(group.id)) return []
    const matches = tools.filter((tool) => group.names.has(tool.name))
    if (matches.length === 0) return []
    return [
      {
        id: `tools:${group.id}`,
        label: t(`capabilities.group.${group.id}`),
        description: t(`capabilities.group.${group.id}.hint`),
        icon: group.icon,
        tools: matches,
      },
    ]
  })
  const knownToolNames = new Set(TOOL_GROUPS.flatMap((group) => [...group.names]))
  const otherTools = tools.filter((tool) => !knownToolNames.has(tool.name) && !CORE_TOOL_NAMES.has(tool.name))
  if (mode !== 'chat')
    groups.push(
      ...otherTools.map((tool) => {
        const presentation = toolPresentation(tool, t)
        return {
          id: `tool:${tool.name}`,
          ...presentation,
          tools: [tool],
        }
      }),
    )
  return [...groups]
}

function skillPresentation(
  skill: SkillEntry,
  t: SkillControlProps['t'],
): {
  label: string
  description: string
  icon: ReactNode
} {
  const name = skill.name.toLowerCase()
  if (name === 'pdf') {
    return {
      label: t('capabilities.skill.pdf'),
      description: t('capabilities.skill.pdf.hint'),
      icon: <IconSkillOutline16 size={14} />,
    }
  }
  if (name === 'word' || name === 'docx') {
    return {
      label: t('capabilities.skill.word'),
      description: t('capabilities.skill.word.hint'),
      icon: <IconListPenOutline16 size={14} />,
    }
  }
  if (name === 'slides' || name === 'ppt' || name === 'pptx' || name === 'presentation') {
    return {
      label: t('capabilities.skill.slides'),
      description: t('capabilities.skill.slides.hint'),
      icon: <IconImageOutline16 size={14} />,
    }
  }
  return {
    label: skill.name,
    description: skill.whenToUse ?? skill.description,
    icon: <IconSkillOutline16 size={14} />,
  }
}

function toolPresentation(
  tool: ToolEntry,
  t: SkillControlProps['t'],
): { label: string; description: string; icon: ReactNode } {
  if (tool.name === 'ask_user_question') {
    return {
      label: t('capabilities.tool.askUser'),
      description: t('capabilities.tool.askUser.hint'),
      icon: <IconQuestionOutline14 size={14} />,
    }
  }
  if (tool.name.startsWith('mcp__')) {
    const [, server = 'MCP', ...parts] = tool.name.split('__')
    const action = parts.join(' ').replaceAll('_', ' ')
    return {
      label: action === '' ? `MCP · ${server}` : `MCP · ${server} · ${action}`,
      description: tool.description,
      icon: <IconCordisPluginOutline14 size={14} />,
    }
  }
  return {
    label: tool.name.replaceAll('_', ' '),
    description: tool.description,
    icon: <IconCordisPluginOutline14 size={14} />,
  }
}

export function SkillControl({
  sessionId,
  useSessions,
  listSkills,
  selectSkills,
  listTools,
  selectTools,
  t,
}: SkillControlProps) {
  // A WangH draft Hero may not have a current Session scope while the host is
  // still activating the injected DSH target.  Keep the extension trigger
  // usable from that Hero by following the host-provided ephemeral id; the
  // RPC face resolves the same id lazily and therefore does not create a chat
  // row.  Once a normal session scope exists its id remains authoritative.
  const [hostSessionId, setHostSessionId] = useState(dshInjectedSessionId)
  const targetSessionId = sessionId ?? hostSessionId
  const runtimeSession = useSessions((state) =>
    targetSessionId === undefined ? undefined : state.byId[targetSessionId],
  )
  const agentPreset = runtimeSession?.agentPreset
  const sessionAvailable = sessionId !== undefined || runtimeSession !== undefined
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [state, setState] = useState<CapabilityState>(INITIAL)
  const lifecycle = useRef({ generation: 0, abort: null as AbortController | null })
  const previousPreset = useRef(agentPreset)
  const mode = skillMode(agentPreset)

  useEffect(() => {
    const updateHostSession = (): void => {
      setHostSessionId(dshInjectedSessionId())
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('wangh:workspace-bound', updateHostSession)
    }
    return () => {
      if (typeof window !== 'undefined') {
        window.removeEventListener('wangh:workspace-bound', updateHostSession)
      }
    }
  }, [])

  useEffect(() => {
    previousPreset.current = agentPreset
    lifecycle.current.generation += 1
    setOpen(false)
    setBusy(false)
    setState(INITIAL)
    return () => {
      lifecycle.current.generation += 1
      lifecycle.current.abort?.abort()
      lifecycle.current.abort = null
    }
  }, [targetSessionId])

  useEffect(() => {
    const previous = previousPreset.current
    previousPreset.current = agentPreset
    if (previous === undefined || agentPreset === undefined || previous === agentPreset) return
    lifecycle.current.generation += 1
    lifecycle.current.abort?.abort()
    lifecycle.current.abort = null
    setOpen(false)
    setBusy(false)
    setState(INITIAL)
  }, [agentPreset])

  useEffect(() => {
    if (!open || !sessionAvailable || state.status !== 'idle') return
    const abort = new AbortController()
    const generation = lifecycle.current.generation
    lifecycle.current.abort = abort
    setState((current) => ({ ...current, status: 'loading', error: null }))
    void Promise.allSettled([listSkills(abort.signal), listTools(abort.signal)]).then(([skills, tools]) => {
      if (lifecycle.current.generation !== generation) return
      lifecycle.current.abort = null
      const errors = [skills, tools]
        .filter((result): result is PromiseRejectedResult => result.status === 'rejected')
        .map((result) => (result.reason instanceof Error ? result.reason.message : String(result.reason)))
      setState({
        status: 'ready',
        skills: skills.status === 'fulfilled' ? skills.value : [],
        tools: tools.status === 'fulfilled' ? tools.value : [],
        error: errors.length === 0 ? null : errors.join(' · '),
      })
    })
  }, [listSkills, listTools, open, sessionAvailable, state.status])

  const applySelection = async (
    nextTools: readonly string[] | undefined,
    nextSkills: readonly string[] | undefined,
  ): Promise<void> => {
    if (busy) return
    const generation = lifecycle.current.generation
    setBusy(true)
    try {
      const [selectedTools, selectedSkills] = await Promise.all([
        nextTools === undefined
          ? Promise.resolve(state.tools.filter((item) => item.enabled).map((item) => item.name))
          : selectTools(nextTools),
        nextSkills === undefined
          ? Promise.resolve(state.skills.filter((item) => item.enabled).map((item) => item.name))
          : selectSkills(nextSkills),
      ])
      if (lifecycle.current.generation !== generation) return
      const toolSet = new Set(selectedTools)
      const skillSet = new Set(selectedSkills)
      setState((current) => ({
        ...current,
        status: 'ready',
        error: null,
        tools: current.tools.map((item) => ({ ...item, enabled: toolSet.has(item.name) })),
        skills: current.skills.map((item) => ({ ...item, enabled: skillSet.has(item.name) })),
      }))
    } catch (reason) {
      if (lifecycle.current.generation !== generation) return
      setState((current) => ({
        ...current,
        error: reason instanceof Error ? reason.message : String(reason),
      }))
    } finally {
      if (lifecycle.current.generation === generation) setBusy(false)
    }
  }

  const groups = toolGroups(mode, state.tools, t)
  const skills = mode === 'chat' ? [] : state.skills
  const enabledTools = new Set(state.tools.filter((item) => item.enabled).map((item) => item.name))
  const enabledSkills = new Set(state.skills.filter((item) => item.enabled).map((item) => item.name))
  const visibleToolNames = new Set(groups.flatMap((group) => group.tools.map((tool) => tool.name)))
  const selectableToolNames = new Set(
    state.tools.filter((tool) => visibleToolNames.has(tool.name)).map((tool) => tool.name),
  )
  const visibleSkillNames = new Set(skills.map((skill) => skill.name))
  const selectedIds = [
    ...groups.filter((group) => group.tools.every((tool) => enabledTools.has(tool.name))).map((group) => group.id),
    ...skills.filter((skill) => enabledSkills.has(skill.name)).map((skill) => `skill:${skill.name}`),
  ]
  const selectableCount = groups.length + skills.length
  const selectedCount = selectedIds.length
  const entries: MenuEntry[] =
    state.status === 'loading' || (open && state.status === 'idle')
      ? [{ id: '__loading__', label: t('capabilities.loading'), disabled: true }]
      : [
          ...(state.error === null
            ? []
            : [{ id: '__error__', label: state.error, disabled: true } satisfies MenuEntry]),
          ...(selectableCount === 0
            ? state.error === null
              ? [{ id: '__empty__', label: t('capabilities.empty'), disabled: true } satisfies MenuEntry]
              : []
            : [
                ...groups.map(
                  (group): MenuEntry => ({
                    id: group.id,
                    icon: group.icon,
                    label: group.label,
                    tooltip: group.description,
                    toggle: true,
                    disabled: busy,
                  }),
                ),
                ...skills.map((skill): MenuEntry => {
                  const presentation = skillPresentation(skill, t)
                  return {
                    id: `skill:${skill.name}`,
                    icon: presentation.icon,
                    label: presentation.label,
                    tooltip: presentation.description,
                    toggle: true,
                    disabled: busy,
                  }
                }),
              ]),
        ]
  const footer: MenuEntry[] =
    selectableCount === 0
      ? []
      : [
          {
            id: '__enable_all__',
            label: t('capabilities.enableAll'),
            icon: <IconCheckOutline16 size={14} />,
            disabled: busy || selectedCount === selectableCount,
          },
          {
            id: '__disable_all__',
            label: t('capabilities.disableAll'),
            icon: <IconCloseOutline16 size={14} />,
            disabled: busy || selectedCount === 0,
          },
        ]

  const bulkSelection = (enable: boolean): void => {
    const tools =
      selectableToolNames.size === 0
        ? undefined
        : state.tools
            .filter((tool) => (selectableToolNames.has(tool.name) ? enable : tool.enabled))
            .map((tool) => tool.name)
    const selectedSkills = state.skills
      .filter((skill) => (visibleSkillNames.has(skill.name) ? enable : skill.enabled))
      .map((skill) => skill.name)
    void applySelection(tools, selectedSkills)
  }

  if (targetSessionId === undefined) return null

  return (
    <Menu
      open={open}
      onClose={() => {
        setOpen(false)
      }}
      items={entries}
      footer={footer}
      selectedIds={selectedIds}
      onSelect={(id) => {
        if (id === '__enable_all__' || id === '__disable_all__') {
          setOpen(false)
          bulkSelection(id === '__enable_all__')
          return
        }
        if (id.startsWith('skill:')) {
          const name = id.slice('skill:'.length)
          const next = new Set(enabledSkills)
          if (next.has(name)) next.delete(name)
          else next.add(name)
          void applySelection(
            undefined,
            state.skills.filter((skill) => next.has(skill.name)).map((skill) => skill.name),
          )
          return
        }
        const group = groups.find((item) => item.id === id)
        if (group === undefined) return
        const next = new Set(enabledTools)
        const enabled = group.tools.every((tool) => next.has(tool.name))
        for (const tool of group.tools) {
          if (enabled) next.delete(tool.name)
          else next.add(tool.name)
        }
        void applySelection(
          state.tools.filter((tool) => next.has(tool.name)).map((tool) => tool.name),
          undefined,
        )
      }}
      side="top"
      align="start"
      portal
      anchor={
        <button
          type="button"
          className={css.trigger}
          aria-label={t('capabilities.open')}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-busy={busy || state.status === 'loading' || (open && !sessionAvailable)}
          title={state.error ?? t('capabilities.hint')}
          onClick={() => {
            setOpen((value) => !value)
          }}
        >
          <IconIntegrationsOutline16 />
          <span className={css.triggerLabel}>{t('capabilities.open')}</span>
          <IconChevronDownOutline14 className={css.chevron} />
        </button>
      }
    />
  )
}
