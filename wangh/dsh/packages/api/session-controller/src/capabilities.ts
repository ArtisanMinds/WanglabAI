/** Session-owned tool and skill choices restored into the official Agent composition. */
import type { Context } from '@deepseek-ai/cordis'
import type { Agent } from '@deepseek-ai/dsh-agent'
import type { SessionEventMap } from '@deepseek-ai/dsh-session'
import type {} from '@deepseek-ai/dsh-tools'
import type {} from '@deepseek-ai/dsh-skill'
import type {} from '@deepseek-ai/dsh-agent-preset-registry'
import type { ProjectionHandle, ProjectionDefinition } from '@deepseek-ai/dsh-session-projection'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import { z } from 'zod'
import { IMAGE_GENERATION_SKILL } from './image-tool.ts'
import type { SessionToolChoice, SessionSelectToolsRequest, SessionBindModelRequest } from './types.ts'

const CORE = new Set(['bash', 'pwsh', 'read', 'read_image', 'write', 'edit', 'str_replace_editor', 'glob', 'grep'])
const WORK = new Set(['skill', 'web_search', 'web_fetch', 'lsp', 'todo_write', 'get_goal', 'update_goal', 'job_output', 'job_list', 'job_kill', 'interrupt_agent', 'list_agents', 'wait_agent', 'ask_user_question', 'exit_plan_mode'])
const TEAM = new Set(['team_task_create', 'team_task_list', 'team_task_get', 'team_task_update'])
const DELEGATION = new Set(['subagent', 'subagent_fork', 'list_subagent_models', 'send_message', 'workflow', 'ralph', ...TEAM])
const WORKFLOW = new Set(['workflow', 'ralph'])
/** Run-owned reading and writing tools remain available when installed by the Host. */
const LIBRARY = new Set(['library_search', 'library_paper', 'library_update_paper', 'library_graph', 'writing_files', 'writing_read', 'writing_edit'])
const BROWSER = new Set(['browser_tabs', 'browser_snapshot', 'browser_action'])

function selectable(name: string, preset: string | undefined, writing = false): boolean {
  if (writing) return name === 'writing_files' || name === 'writing_read' || name === 'writing_edit'
    || name === 'web_search' || name === 'web_fetch' || name === 'web_research'
  return LIBRARY.has(name) || BROWSER.has(name) || preset !== 'minimal' || CORE.has(name) || name === 'web_search' || name === 'web_fetch' || name === 'generate_image' || name === 'web_research'
}
function required(name: string, preset: string | undefined): boolean {
  return LIBRARY.has(name) || BROWSER.has(name) || (preset === 'minimal' || preset === 'standard') && (CORE.has(name) || preset === 'standard' && WORK.has(name))
}
function enabledByDefault(name: string, preset: string | undefined): boolean {
  return name !== 'generate_image' && name !== 'web_research' && !DELEGATION.has(name) && ((preset !== 'minimal' && preset !== 'standard') || required(name, preset))
}

type ToolSelection = SessionEventMap['tool/selection'] | null
type SkillSelection = SessionEventMap['skill/selection'] | null

function selectedTool(name: string, preset: string | undefined, selection: ToolSelection | undefined,
  defaults: SessionBindModelRequest['webToolDefaults']): boolean {
  // Retain the persisted switch key so existing conversations need no log rewrite.
  if (name === 'web_fetch' || name === 'web_search') {
    return selection?.webToolOverrides?.fetch ?? defaults?.search ?? defaults?.fetch ?? true
  }
  if (selection?.source === 'user') return selection.tools.includes(name)
  return selection === null || selection === undefined ? enabledByDefault(name, preset) : selection.tools.includes(name)
}

declare module '@deepseek-ai/dsh-session-projection/types' {
  interface SessionProjectionMap {
    enabledSkills: SkillSelection
  }
}

const toolSelectionSchema = z.object({
  tools: z.array(z.string()), source: z.literal('user').optional(), subagentsEnabled: z.boolean().optional(),
  webToolOverrides: z.object({ fetch: z.boolean().optional() }).strict()
    .transform(({ fetch }) => fetch === undefined ? {} : { fetch }).optional(),
}).strict().transform(({ tools, source, subagentsEnabled, webToolOverrides }) => ({
  tools, ...source === undefined ? {} : { source },
  ...subagentsEnabled === undefined ? {} : { subagentsEnabled },
  ...webToolOverrides === undefined ? {} : { webToolOverrides },
})).nullable()
const skillSelectionSchema = z.object({ skills: z.array(z.string()), source: z.literal('user').optional() })
  .strict().transform(({ skills, source }) => ({ skills, ...source === undefined ? {} : { source } })).nullable()

/** Owns volatile restriction disposers; authoritative choices live in Session projections. */
export class SessionCapabilities {
  private toolSelection!: ProjectionHandle<ToolSelection>
  private skillSelection!: ProjectionHandle<SkillSelection>
  private readonly owned = new WeakSet<Agent>()
  private readonly toolRestrictions = new WeakMap<Agent, () => void>()
  private readonly skillRestrictions = new WeakMap<Agent, () => void>()
  private readonly capabilitySkillDenials = new WeakMap<Agent, () => void>()
  private readonly webToolDefaults = new WeakMap<Agent, SessionBindModelRequest['webToolDefaults']>()

  /** @param ctx - official Session Controller context. */
  constructor(private readonly ctx: Context) {
    ctx.on('session/event', (session, event) => {
      if (event.type !== 'agent-preset/selected') return
      const agent = ctx.agents.get(session.id)
      if (agent?.session === session) this.restore(agent, event.data.agentPreset)
    })
    ctx.on('subagent/authorize', (parent) => {
      let session = parent.session
      while (session.header.origin === 'subagent') {
        const ancestor = session.header.parentSession === undefined ? undefined : ctx.sessions.get(session.header.parentSession)
        if (ancestor === undefined) throw new RemoteError('session/delegation-disabled', 'The parent conversation is unavailable.', {})
        session = ancestor
      }
      const preset = this.presetForSession(session)
      const selected = this.toolSelection.stateOf(session)
      if (preset === 'minimal' || !selected?.tools.some(name => DELEGATION.has(name))) {
        throw new RemoteError('session/delegation-disabled', 'Enable Subagents or Workflows before delegating work.', {})
      }
    })
  }

  /** Acquire the private readers before Agent setup can restore selections. */
  async initialize(): Promise<void> {
    this.toolSelection = await this.ctx.sessionProjections.register({
      key: 'enabledTools', stateVersion: 1, stateSchema: toolSelectionSchema, init: () => null,
      apply: (state, event) => event.type !== 'tool/selection' ? state
        : event.data.source === undefined && event.data.subagentsEnabled !== true
          ? { ...event.data, tools: event.data.tools.filter(name => !DELEGATION.has(name)) }
          : event.data,
      wire: { viewSchema: toolSelectionSchema, view: state => state },
    } satisfies ProjectionDefinition<'enabledTools', ToolSelection>)
    this.skillSelection = await this.ctx.sessionProjections.register({
      key: 'enabledSkills', stateVersion: 1, stateSchema: skillSelectionSchema, init: () => null,
      apply: (state, event) => event.type !== 'skill/selection' ? state
        : event.data.source === undefined && event.data.skills.length === 0 ? null : event.data,
      wire: { viewSchema: skillSelectionSchema, view: state => state },
    } satisfies ProjectionDefinition<'enabledSkills', SkillSelection>)
  }

  /**
   * Pin a new conversation's combined web choice in the existing tool selection.
   * @param agent - newly created or reusable blank conversation.
   * @param defaults - initial model defaults sampled by the embedding Host.
   */
  pinInitialWebTools(agent: Agent, defaults: SessionBindModelRequest['webToolDefaults']): void {
    const previous = this.toolSelection.stateOf(agent.session)
    if (previous?.webToolOverrides?.fetch !== undefined) return
    const fetch = defaults?.search ?? defaults?.fetch ?? true
    const tools = previous?.tools ?? this.listTools(agent).filter(tool => tool.enabled).map(tool => tool.name)
    agent.session.append('tool/selection', {
      ...previous, tools,
      webToolOverrides: { ...previous?.webToolOverrides, fetch },
    })
    this.restore(agent, this.presetForSession(agent.session))
  }

  /**
   * Apply one admitted model's defaults without replacing an explicit user selection.
   * @param agent - Agent whose run owns the model binding.
   * @param defaults - optional combined web default; omitted defaults to enabled.
   */
  setWebToolDefaults(agent: Agent, defaults: SessionBindModelRequest['webToolDefaults']): void {
    this.webToolDefaults.set(agent, defaults)
    this.restore(agent, this.presetForSession(agent.session))
  }

  /**
   * Restore choices after initial composition or a committed idle preset change.
   * @param agent - official Agent whose capability scope has been composed.
   * @param preset - composed preset identity.
   */
  restore(agent: Agent, preset: string | undefined): void {
    if (!this.owned.has(agent)) {
      this.owned.add(agent)
      agent.ctx.effect(() => () => {
        this.toolRestrictions.get(agent)?.()
        this.skillRestrictions.get(agent)?.()
        this.capabilitySkillDenials.get(agent)?.()
        this.toolRestrictions.delete(agent)
        this.skillRestrictions.delete(agent)
        this.capabilitySkillDenials.delete(agent)
      }, 'session-controller: capability choices')
    }
    const tools = agent.ctx.get('tools')
    const selection = this.toolSelection.stateOf(agent.session)
    if (tools === undefined) {
      if (selection !== null && selection !== undefined) throw new Error('Session tool selection has no tool registry')
    } else {
      const installed = tools.selectableSchemas(agent)
      const writing = installed.some(tool => tool.name === 'writing_files')
      const catalog = installed.filter(tool => selectable(tool.name, preset, writing))
      const selected = catalog.filter(tool => required(tool.name, preset)
        || selectedTool(tool.name, preset, selection, this.webToolDefaults.get(agent))).map(tool => tool.name)
      this.replaceTools(agent, selected, false)
    }
    const skills = this.skillRegistry(agent)
    const skillSelection = this.skillSelection.stateOf(agent.session)
    if (skillSelection !== null && skillSelection !== undefined) {
      if (skills === undefined) throw new Error('Session skill selection has no skill registry')
      this.replaceSkills(agent, skillSelection.skills, false)
    }
    this.syncCapabilitySkills(agent)
  }

  /**
   * List the catalog before the current selection filters it.
   * @param agent - authorized ordinary Agent.
   * @returns installed choices with required tools and delegation groups.
   */
  listTools(agent: Agent): SessionToolChoice[] {
    const preset = this.presetForSession(agent.session)
    const selection = this.toolSelection.stateOf(agent.session)
    const installed = agent.ctx.get('tools')?.selectableSchemas(agent) ?? []
    const writing = installed.some(tool => tool.name === 'writing_files')
    return installed.filter(tool => selectable(tool.name, preset, writing)).map(tool => ({
        name: tool.name, description: tool.description,
        enabled: required(tool.name, preset) || selectedTool(tool.name, preset, selection, this.webToolDefaults.get(agent)),
        required: required(tool.name, preset),
        ...DELEGATION.has(tool.name) ? { group: WORKFLOW.has(tool.name) ? 'workflow' as const : 'subagents' as const } : {},
      })).sort((left, right) => left.name.localeCompare(right.name))
  }

  /**
   * Commit one idle Session's choices without changing another Agent's registry.
   * @param agent - live authorized Agent.
   * @param request - requested complete enabled names and optional delegation consent.
   * @returns normalized enabled names including required tools.
   */
  selectTools(agent: Agent, request: SessionSelectToolsRequest): Promise<string[]> {
    if ([...agent.inbox.nextTurn, ...agent.inbox.nextStep].some(message => message.source.kind === 'user')) throw new RemoteError('session/agent-busy', 'Finish queued messages before changing tools.', { reason: 'queued-messages' })
    return agent.runMaintenance(async () => {
      const catalog = this.listTools(agent)
      const known = new Set(catalog.map(tool => tool.name))
      const unknown = request.tools.find(name => !known.has(name))
      if (unknown !== undefined) throw new RemoteError('session/tool-not-found', `Tool "${unknown}" is not installed.`, {})
      const requested = new Set(request.tools)
      const previous = this.toolSelection.stateOf(agent.session)
      const consent = request.subagentsEnabled ?? previous?.tools.some(name => DELEGATION.has(name)) ?? false
      const webToolOverrides = { ...previous?.webToolOverrides, ...request.webToolOverrides }
      const fetchEnabled = webToolOverrides.fetch ?? this.webToolDefaults.get(agent)?.search
        ?? this.webToolDefaults.get(agent)?.fetch ?? true
      const selected = catalog.filter(tool => (tool.required || (tool.name === 'web_fetch' || tool.name === 'web_search' ? fetchEnabled : requested.has(tool.name)))
        && (!DELEGATION.has(tool.name) || consent)).map(tool => tool.name)
      this.replaceTools(agent, selected, true, webToolOverrides)
      this.syncCapabilitySkills(agent)
      await this.ctx.sessions.flush(agent.session)
      return selected
    })
  }

  /**
   * Commit skill selection while preserving the installed catalog.
   * @param agent - live authorized Agent.
   * @param selected - installed skill names to enable.
   * @returns committed enabled names.
   */
  selectSkills(agent: Agent, selected: string[]): Promise<string[]> {
    if ([...agent.inbox.nextTurn, ...agent.inbox.nextStep].some(message => message.source.kind === 'user')) throw new RemoteError('session/agent-busy', 'Finish queued messages before changing skills.', { reason: 'queued-messages' })
    return agent.runMaintenance(async () => {
      const registry = this.skillRegistry(agent)
      if (registry === undefined) throw new RemoteError('session/skills-unavailable', 'Skills are unavailable.', {})
      const known = new Set((await registry.list({ ...agent.session.header.cwd === undefined ? {} : { cwd: agent.session.header.cwd }, scope: agent, includeRestricted: true })).map(skill => skill.name))
      const unknown = selected.find(name => !known.has(name))
      if (unknown !== undefined) throw new RemoteError('session/skill-not-found', `Skill "${unknown}" is not installed.`, {})
      this.replaceSkills(agent, selected, true)
      await this.ctx.sessions.flush(agent.session)
      return [...selected]
    })
  }

  private presetForSession(session: Agent['session']): string | undefined {
    return this.ctx.get('agentPresets')?.presetForSession(session) ?? undefined
  }

  private replaceTools(agent: Agent, selected: string[], record: boolean,
    webToolOverrides?: SessionSelectToolsRequest['webToolOverrides']): void {
    const tools = agent.ctx.get('tools')
    if (tools === undefined) throw new Error('Session has no tools registry')
    const dispose = tools.select(selected)
    try {
      if (record) agent.session.append('tool/selection', {
        tools: selected, source: 'user', subagentsEnabled: selected.some(name => DELEGATION.has(name)),
        ...webToolOverrides?.fetch === undefined ? {} : { webToolOverrides },
      })
    } catch (error) { dispose(); throw error }
    this.toolRestrictions.get(agent)?.()
    this.toolRestrictions.set(agent, dispose)
  }

  /** Keep each bundled tool skill available only while its capability is enabled. */
  private syncCapabilitySkills(agent: Agent): void {
    this.capabilitySkillDenials.get(agent)?.()
    this.capabilitySkillDenials.delete(agent)
    const registry = this.skillRegistry(agent)
    if (registry === undefined) return
    const enabled = new Set(this.listTools(agent).filter(tool => tool.enabled).map(tool => tool.name))
    const deny = [
      ...enabled.has('generate_image') ? [] : [IMAGE_GENERATION_SKILL],
      ...enabled.has('web_research') ? [] : ['professional-search'],
    ]
    if (deny.length > 0) this.capabilitySkillDenials.set(agent, registry.restrict({ deny }, agent.ctx))
  }

  private skillRegistry(agent: Agent): Context['skills'] | undefined {
    return this.ctx.get('agentPresets')?.serviceFor(agent, 'skills') ?? agent.ctx.get('skills')
  }
  private replaceSkills(agent: Agent, selected: string[], record: boolean): void {
    const registry = this.skillRegistry(agent)
    if (registry === undefined) throw new Error('Session has no skill registry')
    // The image skill is not user-selectable; syncCapabilitySkills gates it on the image tool.
    const dispose = registry.restrict({ allow: [...selected, IMAGE_GENERATION_SKILL, 'professional-search'] }, agent.ctx)
    try { if (record) agent.session.append('skill/selection', { skills: selected, source: 'user' }) }
    catch (error) { dispose(); throw error }
    this.skillRestrictions.get(agent)?.()
    this.skillRestrictions.set(agent, dispose)
  }
}
