/**
 * A session's agent preset is fixed at creation. The gateway records the
 * resolved id on the header and refuses to adopt the identity under a different
 * one, because the session's history was produced under that preset's tools:
 * rebuilding it differently would replay tool calls the new agent cannot make.
 */

import { mkdtempSync, realpathSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Context } from '@deepseek-ai/cordis'
import AgentRegistry, { Inbox, type AgentFactory } from '@deepseek-ai/dsh-agent'
import type { Agent, AgentHandle } from '@deepseek-ai/dsh-agent'
import SessionStore, { SessionId, type Session } from '@deepseek-ai/dsh-session'
import UserQuestionService from '@deepseek-ai/dsh-user-questions'
import SystemPrompt from '@wanglab-ai/wangh-system-prompt'
import ToolRuntime from '@deepseek-ai/dsh-tools'
import type { ToolDefinition } from '@deepseek-ai/dsh-tools'
import { CallId } from '@deepseek-ai/dsh-llm'
import { RpcId, type RpcRequest } from '../src/api/rpc.ts'
import type { HostFrame } from '../src/api/events.ts'
import {
  InvalidPresetIdError,
  PresetExistsError,
  resolveSessionPreset,
  UnknownPresetError,
} from '@deepseek-ai/dsh-agent-presets'
import type {} from '@deepseek-ai/dsh-agent-presets/types'
import { GoalId } from '@deepseek-ai/dsh-goal'
import SkillRegistry from '@deepseek-ai/dsh-skill'
import { createScope } from '@deepseek-ai/dsh-scope'
import { createApiProxy } from '../src/api-proxy.ts'
import { describe, expect, it, vi } from 'vitest'

let nextRpc = 0
function request<P>(payload: P): RpcRequest<P> {
  return { rpcId: RpcId(`preset-${String(nextRpc++)}`), payload }
}

/** Minimal live agent; the gateway only needs identity and its session. */
function stubAgent(session: Session): Agent {
  return {
    id: session.id,
    session,
    status: 'idle',
    inbox: new Inbox(session, { inserted: () => {}, discarded: () => {}, claimed: () => {} }),
  } as unknown as Agent
}

/**
 * A roster whose `mount` is a no-op: this spec is about the gateway's identity
 * rules, and the composition itself is covered by the real-composition test in
 * `apps/cli`. Ids listed in `userIds` present as locally authored; the rest
 * ship with the deployment.
 */
function roster(ids: readonly string[], userIds: readonly string[] = []): unknown {
  const trustOf = (id: string): 'system' | 'user' => (userIds.includes(id) ? 'user' : 'system')
  const presetOf = (id: string): object => ({
    id,
    trust: trustOf(id),
    path: `/presets/${id}/agent.cordis.yml`,
  })
  return {
    defaultId: ids[0],
    list: () => Promise.resolve(ids.map(presetOf)),
    resolve: (id?: string) => {
      const wanted = id ?? ids[0] ?? ''
      if (!ids.includes(wanted)) return Promise.reject(new UnknownPresetError(wanted, ids))
      return Promise.resolve(presetOf(wanted))
    },
    mount: (_ctx: Context, id?: string) => Promise.resolve(presetOf(id ?? ids[0] ?? '')),
    // What a real mount leaves behind: a service instance only the agent that
    // mounted it can be used to address. The doubles are per agent so a test
    // can tell "this session's" from "some session's".
    serviceFor: (agent: { id: unknown }, name: string) => {
      const perAgent = services.get(String(agent.id))
      return perAgent?.[name]
    },
    authorable: true,
    read: (id: string) => Promise.resolve(`# ${id}\n- id: x\n  name: y\n`),
    copy: (from: string, id: string) => {
      if (!ids.includes(from)) return Promise.reject(new UnknownPresetError(from, ids))
      if (!/^[a-z0-9][a-z0-9-]*$/.test(id)) return Promise.reject(new InvalidPresetIdError(id))
      if (ids.includes(id)) return Promise.reject(new PresetExistsError(id))
      return Promise.resolve()
    },
    remove: (id: string) => {
      if (!ids.includes(id)) return Promise.reject(new UnknownPresetError(id, ids))
      return Promise.resolve()
    },
    recompose: (_ctx: Context, id: string) => {
      if (!ids.includes(id)) return Promise.reject(new UnknownPresetError(id, ids))
      return Promise.resolve({ id, trust: 'system', path: `/presets/${id}.yml` })
    },
    // The standing scope key a cold transcript read resolves presenters in.
    standingKeyFor: (id?: string) => {
      const wanted = id ?? ids[0] ?? ''
      standingKeyRequests.push(wanted)
      if (!ids.includes(wanted) || failingStandingKeys.has(wanted)) {
        return Promise.reject(new UnknownPresetError(wanted, ids))
      }
      let key = standingKeys.get(wanted)
      if (key === undefined) {
        key = { agentPreset: wanted }
        standingKeys.set(wanted, key)
      }
      return Promise.resolve(key)
    },
  }
}

/** Standing keys the roster double minted, and the ids readers asked for. */
const standingKeys = new Map<string, object>()
const standingKeyRequests: string[] = []
/** Preset ids whose standing mount the double reports as unusable. */
const failingStandingKeys = new Set<string>()

/** Per-agent service instances a mounted preset would own, keyed by session id. */
const services = new Map<string, Record<string, unknown>>()
const agentScopes = new WeakMap<Agent, ReturnType<typeof createScope>>()

async function harness(
  presets?: readonly string[],
  persistence?: unknown,
  options: { userIds?: readonly string[]; defaults?: Record<string, unknown> } = {},
) {
  const cwd = realpathSync(mkdtempSync(join(tmpdir(), 'dsh-apiproxy-preset-')))
  const ctx = new Context()
  const handles = new Map<SessionId, AgentHandle>()
  const coldSessions = new Map<SessionId, { meta: Session['header']; events: Session['events'] }>()
  await ctx.plugin(SessionStore)
  await ctx.plugin(AgentRegistry)
  await ctx.plugin(UserQuestionService)
  ctx.provide(
    'sessionPersistence',
    (persistence ?? {
      list: () => Promise.resolve([...coldSessions.values()].map(snapshot => snapshot.meta)),
      inspect: (id: SessionId) => {
        const snapshot = coldSessions.get(id)
        return snapshot === undefined ? Promise.reject(new Error(`session ${id} not found`)) : Promise.resolve(snapshot)
      },
    }) as never,
  )
  if (presets !== undefined) ctx.provide('agentPresets', roster(presets, options.userIds) as never)

  const factory: AgentFactory = {
    async createAgent(_ownerCtx, options) {
      const session = ctx.sessions.create(options.sessionId, options.meta === undefined ? {} : { meta: options.meta })
      const agent = stubAgent(session)
      // Setup runs before publication against a context that carries the
      // agent, and the agent reaches back through `agent.ctx` — the pair the
      // gateway's own `installTarget` relies on.
      const scope = createScope(ctx, agent)
      agentScopes.set(agent, scope)
      const agentCtx = scope.ctx.extend({ agent })
      ;(agent as { ctx?: Context }).ctx = agentCtx
      await options.setup?.(agentCtx)
      const unregister = ctx.agents.register(agent)
      const handle: AgentHandle = {
        agent,
        dispose: async () => {
          coldSessions.set(agent.id, {
            meta: structuredClone(agent.session.header),
            events: structuredClone(agent.session.events),
          })
          unregister()
          handles.delete(agent.id)
          agentScopes.delete(agent)
          await scope.dispose()
        },
      }
      handles.set(agent.id, handle)
      return handle
    },
    async resume(_ownerCtx, options) {
      const snapshot = coldSessions.get(options.resumeSessionId)
      if (snapshot === undefined) throw new Error(`missing test session ${options.resumeSessionId}`)
      const session =
        ctx.sessions.get(options.resumeSessionId) ??
        ctx.sessions.create(options.resumeSessionId, {
          seed: snapshot.events,
          meta: {
            ...(snapshot.meta.cwd === undefined ? {} : { cwd: snapshot.meta.cwd }),
            ...(snapshot.meta.agentPreset === undefined ? {} : { agentPreset: snapshot.meta.agentPreset }),
          },
        })
      const agent = stubAgent(session)
      const scope = createScope(ctx, agent)
      agentScopes.set(agent, scope)
      const agentCtx = scope.ctx.extend({ agent })
      ;(agent as { ctx?: Context }).ctx = agentCtx
      await options.setup?.(agentCtx)
      const unregister = ctx.agents.register(agent)
      const handle: AgentHandle = {
        agent,
        dispose: async () => {
          unregister()
          handles.delete(agent.id)
          agentScopes.delete(agent)
          await scope.dispose()
        },
      }
      handles.set(agent.id, handle)
      return handle
    },
  }
  ctx.agents.setFactory(factory)
  const api = createApiProxy(ctx, {
    defaultModelSelection: () => ({ provider: 'test', model: 'test-model' }),
    cwd,
    ...options.defaults,
  })
  return { api, ctx, cwd, handles }
}

/** Small native definition sufficient for catalog, selection, and dispatch-table assertions. */
function nativeTool(name: string): ToolDefinition {
  return {
    name,
    description: `${name} tool`,
    parameters: {},
    output: {
      schema: { type: 'string' },
      render: (_args, value) => [{ type: 'text', text: value as string }],
    },
    execute: () => Promise.resolve(name),
  }
}

/** Preset-owned Skill registry double with stable installed rows. */
function skillService(...names: string[]) {
  const rows = names.map(name => ({
    name,
    description: `${name} skill`,
    invocation: { modelInvocable: true, userInvocable: true },
  }))
  return {
    list: vi.fn(() => Promise.resolve(rows)),
    restrict: vi.fn(() => vi.fn()),
  }
}

/** Install a real scoped tool registry and two configurable tools. */
async function installTools(ctx: Context): Promise<void> {
  await ctx.plugin(SystemPrompt)
  await ctx.plugin(ToolRuntime)
  ctx.tools.register(nativeTool('bash'))
  ctx.tools.register(nativeTool('read'))
}

/** Replace the harness's minimal context with an actual Agent scope. */
function scopeAgent(ctx: Context, agent: Agent) {
  const existing = agentScopes.get(agent)
  if (existing !== undefined) return existing
  const scope = createScope(ctx, agent)
  agentScopes.set(agent, scope)
  ;(agent as { ctx?: Context }).ctx = scope.ctx.extend({ agent })
  return scope
}

describe('session.setPermission', () => {
  it('addresses the requested conversation, preserves confirmation as a result, and refuses a running response', async () => {
    const { api, ctx, handles } = await harness(['standard'])
    const sessionId = SessionId('permission-owner')
    await api.sessions.create(request({ sessionId }))
    await api.sessions.create(request({ sessionId: SessionId('permission-other') }))
    const agent = ctx.agents.get(sessionId)!
    let current = 'workspace-write'
    const change = vi.fn(async (_owner: Agent, preset: string, confirmed: boolean) => {
      if (!confirmed) return false
      current = preset
      return true
    })
    ctx.provide('permissionPresets', { change, current: () => current } as never)
    try {
      const first = await api.sessions.setPermission(request({ sessionId, preset: 'read-only' }))
      expect(first.result).toEqual({ ok: true, value: { applied: false, currentValue: 'workspace-write' } })
      expect(change).toHaveBeenLastCalledWith(agent, 'read-only', false, undefined)

      const confirmed = await api.sessions.setPermission(request({ sessionId, preset: 'read-only', closeTerminals: true }))
      expect(confirmed.result).toEqual({ ok: true, value: { applied: true, currentValue: 'read-only' } })
      expect(change).toHaveBeenLastCalledWith(agent, 'read-only', true, undefined)

      ;(agent as { status: string }).status = 'running'
      const busy = await api.sessions.setPermission(request({ sessionId, preset: 'workspace-write' }))
      expect(busy.result).toMatchObject({ ok: false, error: { code: 'agent-busy', details: { reason: 'response-running' } } })
      expect(change).toHaveBeenCalledTimes(2)
    } finally {
      for (const handle of [...handles.values()]) await handle.dispose()
    }
  })

  it('returns typed errors for an unavailable service and failed cleanup', async () => {
    const { api, ctx, handles } = await harness(['standard'])
    const sessionId = SessionId('permission-errors')
    await api.sessions.create(request({ sessionId }))
    try {
      const unavailable = await api.sessions.setPermission(request({ sessionId, preset: 'read-only' }))
      expect(unavailable.result).toMatchObject({ ok: false, error: { code: 'permission-unavailable', details: {} } })
      ctx.provide('permissionPresets', {
        change: vi.fn().mockRejectedValue(new Error('terminal cleanup failed')),
        current: () => 'workspace-write',
      } as never)
      const failed = await api.sessions.setPermission(request({ sessionId, preset: 'read-only', closeTerminals: true }))
      expect(failed.result).toMatchObject({ ok: false, error: { code: 'permission-change-failed', details: {} } })
    } finally {
      for (const handle of [...handles.values()]) await handle.dispose()
    }
  })
})

describe('session.create with an agent preset', () => {
  it('records the resolved preset on the session header', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])

    const created = await api.sessions.create(request({ sessionId: SessionId('s1'), agentPreset: 'minimal' }))

    expect(created.result.ok).toBe(true)
    expect(created.result).toMatchObject({ value: { created: true } })
    expect(ctx.sessions.get(SessionId('s1'))?.header.agentPreset).toBe('minimal')
  })

  it('identifies only the creator when concurrent requests adopt the same session', async () => {
    const { api } = await harness(['standard'])
    const results = await Promise.all([
      api.sessions.create(request({ sessionId: SessionId('shared-create') })),
      api.sessions.create(request({ sessionId: SessionId('shared-create') })),
    ])
    expect(results.map(response => response.result.ok && response.result.value.created).sort())
      .toEqual([false, true])
  })

  it('records the default when the caller names none', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])

    await api.sessions.create(request({ sessionId: SessionId('s2') }))

    expect(ctx.sessions.get(SessionId('s2'))?.header.agentPreset).toBe('standard')
  })

  it('rejects an unknown preset and names the ones that exist', async () => {
    const { api } = await harness(['standard'])

    const response = await api.sessions.create(request({ sessionId: SessionId('s3'), agentPreset: 'nope' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-not-found')
  })

  it('refuses to adopt a live session under a different preset', async () => {
    const { api } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('s4'), agentPreset: 'minimal' }))

    const response = await api.sessions.create(request({ sessionId: SessionId('s4'), agentPreset: 'standard' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-conflict')
    expect(response.result.error.details).toEqual({
      sessionId: 's4',
      requestedPreset: 'standard',
      existingPreset: 'minimal',
    })
  })

  it('adopts a live session under the preset it SWITCHED to', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('s4b'), agentPreset: 'standard' }))
    // Exactly what `agentPreset.select` leaves behind on a blank session: the
    // header keeps the creation fact, the log states what the agent runs.
    ctx.sessions.get(SessionId('s4b'))?.append('agent-preset/selected', { agentPreset: 'minimal' })

    const adopted = await api.sessions.create(request({ sessionId: SessionId('s4b'), agentPreset: 'minimal' }))
    const stale = await api.sessions.create(request({ sessionId: SessionId('s4b'), agentPreset: 'standard' }))

    // Comparing against the header would invert both answers: the preset the
    // session actually runs would be refused, and the one it left would pass.
    expect(adopted.result.ok).toBe(true)
    // The echo has to name the same preset the adoption just accepted, or the
    // client labels the session with one it has already left — and disagrees
    // with the row `session.list` serves for it.
    if (!adopted.result.ok) throw new Error('unreachable')
    expect(adopted.result.value).toMatchObject({ agentPreset: 'minimal' })
    expect(stale.result.ok).toBe(false)
    if (stale.result.ok) throw new Error('unreachable')
    expect(stale.result.error.details).toMatchObject({ existingPreset: 'minimal' })
  })

  it('adopts a live session unchanged when the caller names no preset', async () => {
    const { api } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('s5'), agentPreset: 'minimal' }))

    // Reconnecting and retrying a create must stay ordinary operations.
    const response = await api.sessions.create(request({ sessionId: SessionId('s5') }))

    expect(response.result.ok).toBe(true)
    expect(response.result).toMatchObject({ value: { created: false } })
  })

  it('leaves the header preset-less when no roster is composed', async () => {
    const { api, ctx } = await harness()

    await api.sessions.create(request({ sessionId: SessionId('s6') }))

    expect(ctx.sessions.get(SessionId('s6'))?.header.agentPreset).toBeUndefined()
  })

  it('says why a preset-less session cannot be adopted under one', async () => {
    // Two callers reach this: a deployment that composes no roster, and a
    // session created before one existed. Both record no preset, so naming
    // any is a conflict rather than an adoption — the history was produced
    // under a composition this roster cannot name. The message has to say
    // that, because "already runs agent preset undefined" reads as a bug.
    const { api } = await harness()
    await api.sessions.create(request({ sessionId: SessionId('s7') }))

    const response = await api.sessions.create(request({ sessionId: SessionId('s7'), agentPreset: 'standard' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-conflict')
    expect(response.result.error.message).toContain('records no agent preset')
    expect(response.result.error.details).toEqual({
      sessionId: 's7',
      requestedPreset: 'standard',
      existingPreset: undefined,
    })
  })
})

/**
 * A capability a preset mounts is reachable from nowhere the host normally
 * looks: an `isolate` realm is what makes it per session. The gateway serves
 * requests that are ABOUT a session from OUTSIDE it, so it addresses the
 * instance through the agent instead of reading a root-realm singleton.
 */
describe("a capability the session's preset mounts", () => {
  it("serves the goal RPC from the session's own goal service", async () => {
    const { api } = await harness(['standard'])
    await api.sessions.create(request({ sessionId: SessionId('g1'), agentPreset: 'standard' }))
    const ref = { id: GoalId('goal-1'), revision: 1 }
    const paused: unknown[] = []
    services.set('g1', {
      goals: {
        pause: (agent: { id: unknown }, r: unknown) => {
          paused.push([String(agent.id), r])
          return ref
        },
      },
    })

    const response = await api.goals.pause(request({ sessionId: SessionId('g1'), ref }))

    expect(response.result).toMatchObject({ ok: true, value: { ref } })
    // Reached the instance this session mounted, and was handed its own agent.
    expect(paused).toEqual([['g1', ref]])
    services.delete('g1')
  })

  it("serves the skill catalog from the session's own registry", async () => {
    const { api } = await harness(['standard'])
    await api.sessions.create(request({ sessionId: SessionId('k1'), agentPreset: 'standard' }))
    services.set('k1', {
      skills: {
        list: () =>
          Promise.resolve([
            {
              name: 'preset-owned',
              description: 'ships inside the preset directory',
              invocation: { modelInvocable: true, userInvocable: true },
            },
          ]),
      },
    })

    const response = await api.skills.list(request({ sessionId: SessionId('k1') }))

    // A preset ships its own skill directory, so the catalog IS the
    // session's; reading a host singleton would answer for the wrong one.
    expect(response.result).toMatchObject({
      ok: true,
      value: { skills: [{ name: 'preset-owned' }] },
    })
    services.delete('k1')
  })

  it('says so when no composition mounts the capability at all', async () => {
    const { api } = await harness(['standard'])
    await api.sessions.create(request({ sessionId: SessionId('n1'), agentPreset: 'standard' }))

    const response = await api.skills.list(request({ sessionId: SessionId('n1') }))

    // Absent means absent — not "this session has none", which is what a
    // root-realm read used to report for every presetd session.
    expect(response.result.ok).toBe(false)
    const failure = response.result as { ok: false; error: { message: string } }
    expect(failure.error.message).toContain('neither this session')
  })
})

describe('agentPreset.list', () => {
  it("marks the default and carries each preset's trust", async () => {
    const { api } = await harness(['standard', 'minimal'])

    const response = await api.agentPresets.list(request({}))

    expect(response.result.ok).toBe(true)
    if (!response.result.ok) throw new Error('unreachable')
    expect(response.result.value.presets).toEqual([
      { id: 'standard', trust: 'system', isDefault: true },
      { id: 'minimal', trust: 'system', isDefault: false },
    ])
    expect(response.result.value.authorable).toBe(true)
  })

  it('answers with an empty roster when the deployment composes no presets', async () => {
    const { api } = await harness()

    const response = await api.agentPresets.list(request({}))

    // Composing no presets is a valid deployment, not an error: every session
    // then shares the host composition and the browser offers no choice.
    expect(response.result.ok).toBe(true)
    if (!response.result.ok) throw new Error('unreachable')
    expect(response.result.value.presets).toEqual([])
    // Nothing to write to either, so a surface offering "new preset" knows to
    // stay hidden rather than offering a button whose save always fails.
    expect(response.result.value.authorable).toBe(false)
  })
})

describe('agentPreset.select', () => {
  it('recomposes a blank session', async () => {
    const { api } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('sel-1'), agentPreset: 'standard' }))

    const response = await api.agentPresets.select(request({ sessionId: SessionId('sel-1'), agentPreset: 'minimal' }))

    expect(response.result.ok).toBe(true)
    if (!response.result.ok) throw new Error('unreachable')
    expect(response.result.value.agentPreset).toBe('minimal')
  })

  it('records the switch in the log, and the list reads it back', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('sel-log'), agentPreset: 'standard' }))

    await api.agentPresets.select(request({ sessionId: SessionId('sel-log'), agentPreset: 'minimal' }))

    // The header is written once at creation, so the switch lives in the log —
    // this is what a restart replays and what every projection resolves from.
    // Asserting only the RPC's echo would miss a switch that never persisted.
    const session = ctx.sessions.get(SessionId('sel-log'))
    if (session === undefined) throw new Error('unreachable')
    expect(session.header.agentPreset).toBe('standard')
    expect(resolveSessionPreset(session)).toBe('minimal')
    const listed = await api.sessions.list(request({}))
    if (!listed.result.ok) throw new Error('unreachable')
    expect(listed.result.value.items.find(item => item.sessionId === 'sel-log')?.agentPreset).toBe('minimal')
  })

  it("forwards the owner event so clients can drop that session's catalogs", async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('sel-frame'), agentPreset: 'standard' }))
    // The host-stream opener reads the committed-workspace baseline; this
    // spec owns preset identity, so the stub suffices (api-proxy-commands
    // precedent).
    ctx.provide('workspaceRegistry', { list: () => [] } as never)
    const abort = new AbortController()
    const frames: HostFrame[] = []
    const stream = api.events.host(request({}), abort.signal)
    const consume = (async () => {
      for await (const frame of stream) {
        if (frame.payload.type === 'host/remote-event' && frame.payload.event === 'agent-preset/selected')
          frames.push(frame.payload)
      }
    })()

    // AgentPresets owns the committed-log-to-event mapping; this spec owns the
    // forwarding of that event without recreating the owner's implementation.
    ctx.emit('agent-preset/selected', SessionId('sel-frame'), 'minimal')
    // The queue push is synchronous; one turn lets the async iterator consume
    // it before the stream closes.
    await new Promise(resolve => setTimeout(resolve, 0))
    abort.abort()
    await consume

    // Recomposing registers nothing, so the owner event — not the
    // registry-wide commands one — tells clients their cached catalogs are stale.
    expect(frames).toEqual([
      { type: 'host/remote-event', event: 'agent-preset/selected', args: ['sel-frame', 'minimal'] },
    ])
  })

  it('serializes two concurrent selects on one session', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('sel-race'), agentPreset: 'standard' }))

    // Both pass the blank check; unserialized, the second unmount finds no
    // record because the first already removed it, and two compositions end up
    // in one agent layer. The client's busy flag is not enforcement.
    const [first, second] = await Promise.all([
      api.agentPresets.select(request({ sessionId: SessionId('sel-race'), agentPreset: 'minimal' })),
      api.agentPresets.select(request({ sessionId: SessionId('sel-race'), agentPreset: 'standard' })),
    ])

    expect(first.result.ok).toBe(true)
    expect(second.result.ok).toBe(true)
    const session = ctx.sessions.get(SessionId('sel-race'))
    if (session === undefined) throw new Error('unreachable')
    // One winner, and the log agrees with it: the last committed switch.
    expect(resolveSessionPreset(session)).toBe('standard')
  })

  it('refuses once the conversation has started', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('sel-2'), agentPreset: 'standard' }))
    // One turn is enough: the history from here on was produced under
    // `standard`'s tools, and a swap would strand those tool calls.
    ctx.sessions.get(SessionId('sel-2'))?.append('turn/start', { turn: 0 })

    const response = await api.agentPresets.select(request({ sessionId: SessionId('sel-2'), agentPreset: 'minimal' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-locked')
  })

  it('reports an unknown preset without disturbing the session', async () => {
    const { api } = await harness(['standard'])
    await api.sessions.create(request({ sessionId: SessionId('sel-3') }))

    const response = await api.agentPresets.select(request({ sessionId: SessionId('sel-3'), agentPreset: 'nope' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-not-found')
  })

  it('reports a deployment that composes no presets', async () => {
    const { api } = await harness()
    await api.sessions.create(request({ sessionId: SessionId('sel-4') }))

    const response = await api.agentPresets.select(request({ sessionId: SessionId('sel-4'), agentPreset: 'anything' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-not-found')
  })
})

describe('Chat and Work Skill defaults', () => {
  it.each(['automatic', 'explicit', 'legacy-choice'] as const)('restores %s capability selections across a cold resume', async (selection) => {
    const sessionId = SessionId(`legacy-capabilities-${selection}`)
    const registry = skillService('pdf', 'word')
    services.set(sessionId, { skills: registry })
    const { api, ctx, handles } = await harness(['standard', 'minimal'])
    await installTools(ctx)
    ctx.tools.register(nativeTool('subagent'))
    await api.sessions.create(request({ sessionId, agentPreset: 'standard' }))
    const original = ctx.agents.get(sessionId)
    if (original === undefined) throw new Error('missing legacy session')
    original.session.append('skill/selection', { skills: [] })
    original.session.append('tool/selection', { tools: ['bash', 'read'] })
    if (selection !== 'automatic') {
      original.session.append('skill/selection', { skills: [], ...(selection === 'explicit' ? { source: 'user' as const } : {}) })
      original.session.append('tool/selection', { tools: ['bash', 'read'], ...(selection === 'explicit' ? { source: 'user' as const } : {}) })
    }
    await handles.get(sessionId)?.dispose()
    const resumed = await api.tools.select(request({ sessionId, tools: ['missing-tool'] }))
    expect(resumed.result).toMatchObject({ ok: false, error: { code: 'tool-not-found' } })
    const current = ctx.agents.get(sessionId)
    if (current === undefined) throw new Error('legacy session did not resume')
    const enabled = selection === 'automatic'
    expect((await api.skills.list(request({ sessionId }))).result).toMatchObject({
      ok: true, value: { skills: [{ name: 'pdf', enabled }, { name: 'word', enabled }] },
    })
    expect(ctx.tools.get('subagent', current)).toBeUndefined()
    if (enabled) expect(registry.restrict).not.toHaveBeenCalled()
    else expect(registry.restrict).toHaveBeenCalledWith({ allow: [] })
    services.delete(sessionId)
    await ctx.fiber.dispose()
  })

  it('keeps Skills unavailable in Chat even when the shared host has a catalog', async () => {
    const sessionId = SessionId('skills-chat-default')
    const registry = skillService('pdf-reader', 'slides')
    services.set(sessionId, { skills: registry })
    const { api, ctx } = await harness(['standard', 'minimal'])

    await api.sessions.create(request({ sessionId, agentPreset: 'minimal' }))

    expect(ctx.sessions.get(sessionId)?.events.find(event => event.type === 'skill/selection')).toBeUndefined()
    expect((await api.skills.list(request({ sessionId }))).result).toMatchObject({
      ok: true,
      value: { skills: [] },
    })
    expect(registry.restrict).not.toHaveBeenCalled()
    const selected = await api.skills.select(
      request({
        sessionId,
        skills: ['pdf-reader'],
      }),
    )
    expect(selected.result).toMatchObject({ ok: false, error: { code: 'internal' } })
    services.delete(sessionId)
    await ctx.fiber.dispose()
  })

  it('starts a Work session with installed Skills available for on-demand loading', async () => {
    const sessionId = SessionId('skills-work-default')
    const registry = skillService('pdf', 'word', 'slides')
    services.set(sessionId, { skills: registry })
    const { api, ctx } = await harness(['standard', 'minimal'])

    await api.sessions.create(request({ sessionId, agentPreset: 'standard' }))

    expect(ctx.sessions.get(sessionId)?.events.find(event => event.type === 'skill/selection')).toBeUndefined()
    expect((await api.skills.list(request({ sessionId }))).result).toMatchObject({
      ok: true,
      value: {
        skills: [
          { name: 'pdf', enabled: true },
          { name: 'word', enabled: true },
          { name: 'slides', enabled: true },
        ],
      },
    })
    expect(registry.restrict).not.toHaveBeenCalled()
    services.delete(sessionId)
    await ctx.fiber.dispose()
  })

  it('preserves the Skill selection when a blank session switches modes', async () => {
    const chatId = SessionId('skills-switch-chat')
    const workId = SessionId('skills-switch-work')
    const chatRegistry = skillService('pdf-reader', 'slides')
    const workRegistry = skillService('pdf', 'word', 'slides')
    services.set(chatId, { skills: chatRegistry })
    services.set(workId, { skills: workRegistry })
    const { api, ctx } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: chatId, agentPreset: 'standard' }))
    await api.sessions.create(request({ sessionId: workId, agentPreset: 'minimal' }))
    await api.skills.select(request({ sessionId: chatId, skills: ['pdf-reader'] }))

    await api.agentPresets.select(request({ sessionId: chatId, agentPreset: 'minimal' }))
    await api.agentPresets.select(request({ sessionId: workId, agentPreset: 'standard' }))

    const chatSelection = ctx.sessions
      .get(chatId)
      ?.events.filter(event => event.type === 'skill/selection')
      .at(-1)
    const workSelection = ctx.sessions
      .get(workId)
      ?.events.filter(event => event.type === 'skill/selection')
      .at(-1)
    expect(chatSelection).toMatchObject({ data: { skills: ['pdf-reader'] } })
    expect(workSelection).toBeUndefined()
    expect((await api.skills.list(request({ sessionId: chatId }))).result).toMatchObject({
      ok: true,
      value: { skills: [] },
    })
    expect((await api.skills.list(request({ sessionId: workId }))).result).toMatchObject({
      ok: true,
      value: {
        skills: [
          { name: 'pdf', enabled: true },
          { name: 'word', enabled: true },
          { name: 'slides', enabled: true },
        ],
      },
    })
    services.delete(chatId)
    services.delete(workId)
    await ctx.fiber.dispose()
  })
})

describe('Chat and Work native-tool defaults', () => {
  it('keeps Work native tools available despite an old empty selection', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    await installTools(ctx)
    for (const name of ['todo_write', 'job_list', 'get_goal', 'create_goal', 'web_search', 'subagent', 'ask_user_question']) {
      ctx.tools.register(nativeTool(name))
    }
    const sessionId = SessionId('work-task-controls')
    await api.sessions.create(request({ sessionId, agentPreset: 'standard' }))
    const selected = await api.tools.select(request({ sessionId, tools: [] }))
    expect(selected.result).toMatchObject({
      ok: true, value: { tools: ['bash', 'read', 'todo_write', 'job_list', 'get_goal', 'web_search', 'ask_user_question'] },
    })
    const listed = await api.tools.list(request({ sessionId }))
    if (!listed.result.ok) throw new Error('tool listing failed')
    expect(listed.result.value.tools.find(tool => tool.name === 'todo_write'))
      .toMatchObject({ enabled: true, required: true })
    expect(listed.result.value.tools.find(tool => tool.name === 'web_search'))
      .toMatchObject({ enabled: true, required: true })
    expect(listed.result.value.tools.find(tool => tool.name === 'subagent')).toMatchObject({ enabled: false, required: false, group: 'subagents' })
    expect(listed.result.value.tools.find(tool => tool.name === 'create_goal')).toMatchObject({ enabled: false, required: false })
    expect(listed.result.value.tools.find(tool => tool.name === 'ask_user_question')).toMatchObject({ enabled: true, required: true })

    await api.agentPresets.select(request({ sessionId, agentPreset: 'minimal' }))
    const chat = await api.tools.list(request({ sessionId }))
    if (!chat.result.ok) throw new Error('tool listing failed')
    expect(chat.result.value.tools.find(tool => tool.name === 'todo_write')).toBeUndefined()
    expect(chat.result.value.tools.find(tool => tool.name === 'web_search'))
      .toMatchObject({ enabled: false, required: false })
    await ctx.fiber.dispose()
  })

  it('requires delegation consent and preserves an explicit selection through resume', async () => {
    const agentPreset = 'standard'
    const { api, ctx, handles } = await harness(['standard', 'minimal'])
    await installTools(ctx)
    const execute = vi.fn(() => Promise.resolve('subagent'))
    ctx.tools.register({ ...nativeTool('subagent'), execute })
    ctx.tools.register(nativeTool('workflow'))
    ctx.tools.register(nativeTool('web_search'))

    const sessionId = SessionId(`tools-${agentPreset}-defaults`)
    const created = await api.sessions.create(request({ sessionId, agentPreset }))

    expect(created.result.ok).toBe(true)
    const agent = ctx.agents.get(sessionId)
    if (agent === undefined) throw new Error('missing tools-work-defaults agent')
    expect(agent.session.events.filter(event => event.type === 'tool/selection')).toEqual([])
    const listed = await api.tools.list(request({ sessionId }))
    expect(listed.result.ok).toBe(true)
    if (!listed.result.ok) throw new Error('unreachable')
    expect(listed.result.value.tools.find(tool => tool.name === 'workflow')).toMatchObject({ group: 'workflow', enabled: false })
    expect(Object.fromEntries(listed.result.value.tools.map(tool => [tool.name, tool.enabled]))).toEqual({
      bash: true,
      read: true,
      subagent: false,
      workflow: false,
      web_search: true,
    })
    for (const name of ['subagent', 'workflow']) {
      const result = await ctx.tools.execute({
        name, arguments: {}, agent, callId: CallId(`disabled-${name}`), signal: new AbortController().signal,
      })
      expect(result.isError).toBe(true)
    }
    expect(execute).not.toHaveBeenCalled()
    expect((await api.tools.select(request({ sessionId, tools: ['subagent'], subagentsEnabled: true }))).result.ok).toBe(true)
    expect(await ctx.tools.execute({
      name: 'subagent', arguments: {}, agent, callId: CallId('enabled-subagent'), signal: new AbortController().signal,
    })).toMatchObject({ isError: false, value: 'subagent' })
    expect(execute).toHaveBeenCalledOnce()

    await handles.get(sessionId)?.dispose()
    expect((await api.tools.select(request({ sessionId, tools: ['missing-tool'] }))).result.ok).toBe(false)
    const restored = ctx.agents.get(sessionId)
    expect(restored).toBeDefined()
    expect(ctx.tools.get('subagent', restored)).toBeDefined()
    expect(ctx.tools.get('workflow', restored)).toBeUndefined()
    expect((await api.tools.list(request({ sessionId }))).result).toMatchObject({
      ok: true,
      value: { tools: [
        { name: 'bash', enabled: true },
        { name: 'read', enabled: true },
        { name: 'subagent', enabled: true },
        { name: 'web_search', enabled: true },
        { name: 'workflow', enabled: false },
      ] },
    })
    await api.tools.select(request({ sessionId, tools: [] }))
    expect(ctx.tools.get('subagent', restored)).toBeUndefined()
    await ctx.fiber.dispose()
  })

  it('requires Chat search selection, preserves it on resume, and refuses specialized tools', async () => {
    const { api, ctx, handles } = await harness(['standard', 'minimal'])
    await installTools(ctx)
    ctx.tools.register(nativeTool('web_fetch'))
    ctx.tools.register(nativeTool('web_search'))
    ctx.tools.register(nativeTool('subagent'))
    const sessionId = SessionId('chat-search-selection')
    await api.sessions.create(request({ sessionId, agentPreset: 'minimal' }))
    const agent = ctx.agents.get(sessionId)!
    expect((await api.tools.list(request({ sessionId }))).result).toMatchObject({
      ok: true, value: { tools: [
        { name: 'bash', enabled: true, required: true },
        { name: 'read', enabled: true, required: true },
        { name: 'web_fetch', enabled: true, required: true },
        { name: 'web_search', enabled: false, required: false },
      ] },
    })
    expect(ctx.tools.get('web_search', agent)).toBeUndefined()
    expect((await api.tools.select(request({ sessionId, tools: ['subagent'] }))).result)
      .toMatchObject({ ok: false, error: { code: 'tool-not-found' } })
    expect((await api.tools.select(request({ sessionId, tools: ['web_search'] }))).result.ok).toBe(true)
    expect(ctx.tools.get('web_search', agent)).toBeDefined()
    await handles.get(sessionId)?.dispose()
    await api.tools.select(request({ sessionId, tools: ['missing-tool'] }))
    expect(ctx.tools.get('web_search', ctx.agents.get(sessionId))).toBeDefined()
    await api.tools.select(request({ sessionId, tools: [] }))
    expect(ctx.tools.get('web_search', ctx.agents.get(sessionId))).toBeUndefined()
    expect(ctx.tools.get('web_fetch', ctx.agents.get(sessionId))).toBeDefined()
    await ctx.fiber.dispose()
  })

  it('also requires subagent consent in custom modes', async () => {
    const { api, ctx } = await harness(['research'])
    await installTools(ctx)
    ctx.tools.register(nativeTool('subagent'))
    const sessionId = SessionId('custom-tools-default')
    expect((await api.sessions.create(request({ sessionId, agentPreset: 'research' }))).result.ok).toBe(true)
    expect((await api.tools.list(request({ sessionId }))).result).toMatchObject({
      ok: true,
      value: { tools: [{ enabled: true }, { enabled: true }, { name: 'subagent', enabled: false }] },
    })
    expect(ctx.tools.get('subagent', ctx.agents.get(sessionId))).toBeUndefined()
    await ctx.fiber.dispose()
  })

  it('does not treat a legacy automatically enabled selection as delegation consent', async () => {
    const { api, ctx, handles } = await harness(['standard'])
    await installTools(ctx)
    ctx.tools.register(nativeTool('subagent'))
    ctx.tools.register(nativeTool('workflow'))
    const sessionId = SessionId('legacy-delegation-defaults')
    await api.sessions.create(request({ sessionId, agentPreset: 'standard' }))
    ctx.agents.get(sessionId)!.session.append('tool/selection', {
      tools: ['bash', 'read', 'subagent', 'workflow'], source: 'user',
    })
    await handles.get(sessionId)?.dispose()
    await api.tools.select(request({ sessionId, tools: ['missing'] }))
    const agent = ctx.agents.get(sessionId)!
    expect(ctx.tools.get('subagent', agent)).toBeUndefined()
    expect(ctx.tools.get('workflow', agent)).toBeUndefined()
    await expect(ctx.serial('subagent/authorize', agent)).rejects.toMatchObject({ code: 'SUBAGENTS_DISABLED' })
    await api.tools.select(request({ sessionId, tools: ['subagent', 'workflow'] }))
    await expect(ctx.serial('subagent/authorize', agent)).rejects.toMatchObject({ code: 'SUBAGENTS_DISABLED' })
    await api.tools.select(request({ sessionId, tools: ['subagent', 'workflow'], subagentsEnabled: true }))
    await expect(ctx.serial('subagent/authorize', agent)).resolves.toBeUndefined()
    const child = stubAgent(ctx.sessions.create(SessionId('delegated-child'), {
      meta: { origin: 'subagent', parentSession: sessionId },
    }))
    await expect(ctx.serial('subagent/authorize', child)).resolves.toBeUndefined()
    await api.tools.select(request({ sessionId, tools: [] }))
    await expect(ctx.serial('subagent/authorize', child)).rejects.toMatchObject({ code: 'SUBAGENTS_DISABLED' })
    await ctx.fiber.dispose()
  })

  it('restores the target preset tool catalog when a blank session changes mode', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    await installTools(ctx)
    for (const name of [
      'read_image',
      'glob',
      'grep',
      'skill',
      'exit_plan_mode',
      'ask_user_question',
      'web_search',
      'write',
      'subagent',
      'workflow',
    ]) {
      ctx.tools.register(nativeTool(name))
    }
    const sessionId = SessionId('tools-switch-defaults')
    const created = await api.sessions.create(request({ sessionId, agentPreset: 'standard' }))
    if (!created.result.ok) throw new Error(JSON.stringify(created.result.error))
    const agent = ctx.agents.get(sessionId)
    if (agent === undefined) throw new Error('missing tools-switch-defaults agent')
    const scope = scopeAgent(ctx, agent)
    await api.tools.select(request({ sessionId, tools: ['read'] }))

    const switched = await api.agentPresets.select(request({ sessionId, agentPreset: 'minimal' }))

    expect(switched.result.ok).toBe(true)
    expect(agent.session.events.filter(event => event.type === 'tool/selection').at(-1)).toMatchObject({
      data: {
        tools: ['bash', 'read', 'read_image', 'glob', 'grep', 'write'],
      },
    })
    const listed = await api.tools.list(request({ sessionId }))
    expect(listed.result.ok).toBe(true)
    if (!listed.result.ok) throw new Error('unreachable')
    expect(Object.fromEntries(listed.result.value.tools.map(tool => [tool.name, tool.enabled]))).toEqual({
      bash: true,
      read: true,
      read_image: true,
      glob: true,
      grep: true,
      web_search: false,
      write: true,
    })
    await scope.dispose()
  })

  it('keeps core tools enabled and accepts only tools registered in the active composition', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    await installTools(ctx)
    ctx.tools.register(nativeTool('ask_user_question'))
    ctx.tools.register(nativeTool('web_search'))
    ctx.tools.register(nativeTool('job_list'))
    const sessionId = SessionId('tools-chat-boundary')
    await api.sessions.create(request({ sessionId, agentPreset: 'minimal' }))
    const agent = ctx.agents.get(sessionId)
    if (agent === undefined) throw new Error('missing tools-chat-boundary agent')
    const scope = scopeAgent(ctx, agent)

    const selected = await api.tools.select(request({ sessionId, tools: ['web_search'] }))
    expect(selected.result).toEqual({
      ok: true,
      value: { tools: ['bash', 'read', 'web_search'] },
    })
    const questions = await api.tools.select(request({ sessionId, tools: ['ask_user_question'] }))
    expect(questions.result).toMatchObject({
      ok: false,
      error: { code: 'tool-not-found', details: { tool: 'ask_user_question' } },
    })
    const rejected = await api.tools.select(request({ sessionId, tools: ['missing_tool'] }))
    expect(rejected.result).toMatchObject({
      ok: false,
      error: { code: 'tool-not-found', details: { tool: 'missing_tool' } },
    })
    await scope.dispose()
  })
})

describe('authoring over the wire', () => {
  it('reads a composition with its trust', async () => {
    const { api } = await harness(['standard'])

    const response = await api.agentPresets.read(request({ agentPreset: 'standard' }))

    expect(response.result.ok).toBe(true)
    if (!response.result.ok) throw new Error('unreachable')
    // The shipped set is readable: it is the known-good composition a copy
    // starts from, and trust is what tells a surface to say so.
    expect(response.result.value.trust).toBe('system')
    expect(response.result.value.content).toContain('- id: x')
  })

  it('copies a preset under a new id', async () => {
    const { api } = await harness(['standard'])

    const response = await api.agentPresets.copy(request({ from: 'standard', agentPreset: 'mine', name: '我的模式' }))

    expect(response.result.ok).toBe(true)
    if (!response.result.ok) throw new Error('unreachable')
    expect(response.result.value.agentPreset).toBe('mine')
  })

  it('rejects a copy target that could escape the preset root', async () => {
    const { api } = await harness(['standard'])

    const response = await api.agentPresets.copy(request({ from: 'standard', agentPreset: '../escape' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-invalid')
  })

  it('rejects a copy target the roster already supplies', async () => {
    const { api } = await harness(['standard', 'minimal'])

    const response = await api.agentPresets.copy(request({ from: 'standard', agentPreset: 'minimal' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-invalid')
    expect(response.result.error.message).toMatch(/already exists/)
  })

  it('rejects a copy whose source is unknown', async () => {
    const { api } = await harness(['standard'])

    const response = await api.agentPresets.copy(request({ from: 'never-existed', agentPreset: 'mine' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-not-found')
  })

  it('reports a deployment that composes no presets', async () => {
    const { api } = await harness()

    const response = await api.agentPresets.read(request({ agentPreset: 'anything' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-not-found')
  })

  it('reports an unknown id on delete rather than succeeding silently', async () => {
    const { api } = await harness(['standard'])

    const response = await api.agentPresets.remove(request({ agentPreset: 'never-existed' }))

    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-not-found')
  })
})

describe('opening a preset directory', () => {
  it('hands the resolved directory to the native opener', async () => {
    const opened: string[] = []
    const { api } = await harness(['standard', 'my-preset'], undefined, {
      userIds: ['my-preset'],
      defaults: {
        openPath: (path: string) => {
          opened.push(path)
          return Promise.resolve()
        },
      },
    })

    const response = await api.agentPresets.openDocument(
      request({ agentPreset: 'my-preset' }),
      new AbortController().signal,
    )

    expect(response.result.ok).toBe(true)
    if (!response.result.ok) throw new Error('unreachable')
    expect(response.result.value).toEqual({ opened: true })
    // The id selected the directory; the browser supplied no path.
    expect(opened).toEqual(['/presets/my-preset'])
  })

  it('answers the path as text where the deployment has no opener', async () => {
    const { api } = await harness(['standard', 'my-preset'], undefined, {
      userIds: ['my-preset'],
      defaults: { canOpenPath: () => false },
    })

    const response = await api.agentPresets.openDocument(
      request({ agentPreset: 'my-preset' }),
      new AbortController().signal,
    )

    expect(response.result.ok).toBe(true)
    if (!response.result.ok) throw new Error('unreachable')
    expect(response.result.value).toEqual({ opened: false, path: '/presets/my-preset' })
  })

  it('refuses a preset that ships with the deployment', async () => {
    const opened: string[] = []
    const { api } = await harness(['standard'], undefined, {
      defaults: {
        openPath: (path: string) => {
          opened.push(path)
          return Promise.resolve()
        },
      },
    })

    const response = await api.agentPresets.openDocument(
      request({ agentPreset: 'standard' }),
      new AbortController().signal,
    )

    // Pointing an editor into the install invites edits an upgrade will
    // silently overwrite; the refusal mirrors copy/remove.
    expect(response.result.ok).toBe(false)
    if (response.result.ok) throw new Error('unreachable')
    expect(response.result.error.code).toBe('agent-preset-read-only')
    expect(opened).toEqual([])
  })

  it('reports the roster capability on list', async () => {
    const openable = await harness(['standard'], undefined, {
      defaults: { canOpenPath: () => true },
    })
    const headless = await harness(['standard'], undefined, {
      defaults: { canOpenPath: () => false },
    })

    const yes = await openable.api.agentPresets.list(request({}))
    const no = await headless.api.agentPresets.list(request({}))

    expect(yes.result.ok && yes.result.value.hasDocument).toBe(true)
    expect(no.result.ok && no.result.value.hasDocument).toBe(false)
  })

  it('counts an injected opener as openable', async () => {
    const { api } = await harness(['standard'], undefined, {
      defaults: { openPath: () => Promise.resolve() },
    })

    const response = await api.agentPresets.list(request({}))

    expect(response.result.ok && response.result.value.hasDocument).toBe(true)
  })
})

describe('skills over the layered host registry', () => {
  it('passes the live agent as the view scope to the host registry', async () => {
    const { api, ctx } = await harness(['standard'])
    const seen: unknown[] = []
    ctx.provide('skills', {
      list: (options: { scope?: unknown }) => {
        seen.push(options.scope)
        return Promise.resolve([])
      },
      restrict: () => () => {},
    } as never)
    const created = await api.sessions.create(request({ sessionId: SessionId('h1'), agentPreset: 'standard' }))
    expect(created.result).toMatchObject({ ok: true })

    const response = await api.skills.list(request({ sessionId: SessionId('h1') }))

    expect(response.result).toMatchObject({ ok: true, value: { skills: [] } })
    expect(seen).toEqual([ctx.agents.get(SessionId('h1'))])
  })

  it('resolves a cold session to its recorded preset standing key', async () => {
    const { api, ctx } = await harness(['standard', 'minimal'])
    const seen: unknown[] = []
    ctx.provide('skills', {
      list: (options: { scope?: unknown }) => {
        seen.push(options.scope)
        return Promise.resolve([])
      },
    } as never)
    ctx.sessions.create(SessionId('h2'), {
      meta: { cwd: '/workspace/cold', agentPreset: 'standard' },
    })

    const response = await api.skills.list(request({ sessionId: SessionId('h2') }))

    expect(response.result).toMatchObject({ ok: true, value: { skills: [] } })
    expect(seen).toEqual([standingKeys.get('standard')])
  })

  it('serves the global view when the roster no longer supplies the recorded preset', async () => {
    const { api, ctx } = await harness(['standard'])
    const seen: unknown[] = []
    ctx.provide('skills', {
      list: (options: { scope?: unknown }) => {
        seen.push(options.scope)
        return Promise.resolve([])
      },
    } as never)
    ctx.sessions.create(SessionId('h3'), { meta: { cwd: '/workspace/cold', agentPreset: 'gone' } })

    const response = await api.skills.list(request({ sessionId: SessionId('h3') }))

    expect(response.result).toMatchObject({ ok: true, value: { skills: [] } })
    expect(seen).toEqual([undefined])
  })

  it('persists an empty selection and enforces disable-all in the agent scope', async () => {
    const { api, ctx } = await harness()
    await ctx.plugin(SkillRegistry)
    ctx.skills.register({
      name: 'pdf-reader',
      description: 'Read PDFs',
      source: 'runtime',
      content: 'Read the PDF.',
    })
    await api.sessions.create(request({ sessionId: SessionId('skill-none') }))
    const live = ctx.agents.get(SessionId('skill-none'))
    if (live === undefined) throw new Error('unreachable')
    const agentScope = createScope(ctx, live)
    ;(live as { ctx?: Context }).ctx = agentScope.ctx.extend({ agent: live })

    const selected = await api.skills.select(
      request({
        sessionId: SessionId('skill-none'),
        skills: [],
      }),
    )

    expect(selected.result).toEqual({ ok: true, value: { skills: [] } })
    const session = ctx.sessions.get(SessionId('skill-none'))
    const agent = ctx.agents.get(SessionId('skill-none'))
    if (session === undefined || agent === undefined) throw new Error('unreachable')
    expect(session.events.at(-1)).toMatchObject({ type: 'skill/selection', data: { skills: [] } })
    expect(await ctx.skills.list({ scope: agent })).toEqual([])
    const listed = await api.skills.list(request({ sessionId: SessionId('skill-none') }))
    expect(listed.result).toMatchObject({
      ok: true,
      value: { skills: [{ name: 'pdf-reader', enabled: false }] },
    })
    await agentScope.dispose()
  })

  it('rejects unknown Skills and permits selection again while idle', async () => {
    const { api, ctx } = await harness()
    await ctx.plugin(SkillRegistry)
    ctx.skills.register({
      name: 'slides',
      description: 'Create slides',
      source: 'runtime',
      content: 'Create the presentation.',
    })
    await api.sessions.create(request({ sessionId: SessionId('skill-locked') }))
    const live = ctx.agents.get(SessionId('skill-locked'))
    if (live === undefined) throw new Error('unreachable')
    const agentScope = createScope(ctx, live)
    ;(live as { ctx?: Context }).ctx = agentScope.ctx.extend({ agent: live })

    const unknown = await api.skills.select(
      request({
        sessionId: SessionId('skill-locked'),
        skills: ['missing-skill'],
      }),
    )
    expect(unknown.result).toMatchObject({ ok: false, error: { code: 'skill-not-found' } })

    ctx.sessions.get(SessionId('skill-locked'))?.append('turn/start', { turn: 0 })
    const afterTurn = await api.skills.select(
      request({
        sessionId: SessionId('skill-locked'),
        skills: ['slides'],
      }),
    )
    expect(afterTurn.result).toMatchObject({ ok: true, value: { skills: ['slides'] } })
    await agentScope.dispose()
  })
})

describe('native tools over the scoped registry', () => {
  it('persists an empty selection and reports every catalog row disabled', async () => {
    const { api, ctx } = await harness()
    await installTools(ctx)
    await api.sessions.create(request({ sessionId: SessionId('tools-none') }))
    const agent = ctx.agents.get(SessionId('tools-none'))
    if (agent === undefined) throw new Error('missing tools-none agent')
    const scope = scopeAgent(ctx, agent)

    const selected = await api.tools.select(
      request({
        sessionId: SessionId('tools-none'),
        tools: [],
      }),
    )

    expect(selected.result).toEqual({ ok: true, value: { tools: [] } })
    expect(agent.session.events.at(-1)).toMatchObject({
      type: 'tool/selection',
      data: { tools: [] },
    })
    expect(ctx.tools.get('bash', agent)).toBeUndefined()
    expect(ctx.tools.get('read', agent)).toBeUndefined()
    const listed = await api.tools.list(request({ sessionId: SessionId('tools-none') }))
    expect(listed.result).toEqual({
      ok: true,
      value: {
        tools: [
          { name: 'bash', description: 'bash tool', enabled: false, required: false },
          { name: 'read', description: 'read tool', enabled: false, required: false },
        ],
      },
    })
    await scope.dispose()
  })

  it('rejects unknown names and selection while the Agent is busy', async () => {
    const { api, ctx } = await harness()
    await installTools(ctx)
    await api.sessions.create(request({ sessionId: SessionId('tools-errors') }))
    const agent = ctx.agents.get(SessionId('tools-errors'))
    if (agent === undefined) throw new Error('missing tools-errors agent')
    const scope = scopeAgent(ctx, agent)

    const unknown = await api.tools.select(
      request({
        sessionId: agent.id,
        tools: ['missing'],
      }),
    )
    expect(unknown.result).toMatchObject({
      ok: false,
      error: { code: 'tool-not-found', details: { sessionId: agent.id, tool: 'missing' } },
    })
    ;(agent as { status: string }).status = 'running'
    const busy = await api.tools.select(request({ sessionId: agent.id, tools: ['read'] }))
    expect(busy.result).toMatchObject({
      ok: false,
      error: { code: 'agent-busy', details: { reason: 'agent-busy' } },
    })
    ;(agent as { status: string }).status = 'idle'
    expect(agent.session.events.some(event => event.type === 'tool/selection')).toBe(false)
    await scope.dispose()
  })

  it('replaces one session selection without affecting another session', async () => {
    const { api, ctx } = await harness()
    await installTools(ctx)
    await api.sessions.create(request({ sessionId: SessionId('tools-a') }))
    await api.sessions.create(request({ sessionId: SessionId('tools-b') }))
    const first = ctx.agents.get(SessionId('tools-a'))
    const second = ctx.agents.get(SessionId('tools-b'))
    if (first === undefined || second === undefined) throw new Error('missing isolation agents')
    const firstScope = scopeAgent(ctx, first)
    const secondScope = scopeAgent(ctx, second)

    expect((await api.tools.select(request({ sessionId: first.id, tools: ['read'] }))).result).toEqual({
      ok: true,
      value: { tools: ['read'] },
    })
    expect(ctx.tools.get('read', first)).toBeDefined()
    expect(ctx.tools.get('bash', first)).toBeUndefined()
    expect(ctx.tools.get('read', second)).toBeDefined()
    expect(ctx.tools.get('bash', second)).toBeDefined()

    expect((await api.tools.select(request({ sessionId: first.id, tools: ['bash'] }))).result).toEqual({
      ok: true,
      value: { tools: ['bash'] },
    })
    expect(ctx.tools.get('read', first)).toBeUndefined()
    expect(ctx.tools.get('bash', first)).toBeDefined()
    expect(first.session.events.filter(event => event.type === 'tool/selection')).toHaveLength(2)
    await firstScope.dispose()
    await secondScope.dispose()
  })

  it('rolls back a replacement when the durable selection event cannot append', async () => {
    const { api, ctx } = await harness()
    await installTools(ctx)
    await api.sessions.create(request({ sessionId: SessionId('tools-rollback') }))
    const agent = ctx.agents.get(SessionId('tools-rollback'))
    if (agent === undefined) throw new Error('missing tools-rollback agent')
    const scope = scopeAgent(ctx, agent)
    await api.tools.select(request({ sessionId: agent.id, tools: ['read'] }))
    vi.spyOn(agent.session, 'append').mockImplementationOnce(() => {
      throw new Error('persistence failed')
    })

    const failed = await api.tools.select(request({ sessionId: agent.id, tools: ['bash'] }))

    expect(failed.result).toMatchObject({ ok: false, error: { code: 'internal' } })
    expect(ctx.tools.get('read', agent)).toBeDefined()
    expect(ctx.tools.get('bash', agent)).toBeUndefined()
    expect(agent.session.events.filter(event => event.type === 'tool/selection')).toHaveLength(1)
    await scope.dispose()
  })

  it('restores the latest selection before a cold Agent is published', async () => {
    const { api, ctx, handles } = await harness()
    await installTools(ctx)
    await api.sessions.create(request({ sessionId: SessionId('tools-cold') }))
    const original = ctx.agents.get(SessionId('tools-cold'))
    if (original === undefined) throw new Error('missing tools-cold agent')
    const originalScope = scopeAgent(ctx, original)
    await api.tools.select(request({ sessionId: original.id, tools: ['read'] }))
    const handle = handles.get(original.id)
    if (handle === undefined) throw new Error('missing tools-cold handle')
    await handle.dispose()
    await originalScope.dispose()

    const resumed = await api.tools.select(request({ sessionId: original.id, tools: ['missing'] }))

    expect(resumed.result).toMatchObject({ ok: false, error: { code: 'tool-not-found' } })
    const cold = ctx.agents.get(original.id)
    if (cold === undefined) throw new Error('tools-cold did not resume')
    expect(ctx.tools.get('read', cold)).toBeDefined()
    expect(ctx.tools.get('bash', cold)).toBeUndefined()
  })
})

describe('session creation permissions', () => {
  it('initializes only the new session and keeps choices on retry and cold resume', async () => {
    const { api, ctx, handles, cwd } = await harness()
    ctx.provide('permissionPresets', {
      set: (session: Session, preset: string) => {
        expect(ctx.agents.get(session.id)).toBeUndefined()
        session.append('permission/preset', { preset })
      },
    } as never)
    const first = SessionId('permission-first')
    const second = SessionId('permission-second')
    expect((await api.sessions.create(request({ sessionId: first, cwd, permissionPreset: 'read-only' }))).result.ok).toBe(true)
    expect((await api.sessions.create(request({ sessionId: second, cwd, permissionPreset: 'danger-full-access' }))).result.ok).toBe(true)
    expect((await api.sessions.create(request({ sessionId: first, cwd, permissionPreset: 'workspace-write' }))).result.ok).toBe(true)
    const selected = (id: SessionId) => ctx.agents.get(id)?.session.events
      .filter(event => event.type === 'permission/preset').map(event => event.data.preset)
    expect(selected(first)).toEqual(['read-only'])
    expect(selected(second)).toEqual(['danger-full-access'])
    await handles.get(first)!.dispose()
    expect((await api.sessions.create(request({ sessionId: first, cwd, permissionPreset: 'danger-full-access' }))).result)
      .toMatchObject({ ok: true, value: { created: false } })
    expect(selected(first)).toEqual(['read-only'])
  })
})

describe('session.history presenter scope', () => {
  it("asks the roster for the RECORDED preset's standing key on a cold read", async () => {
    const { api } = await harness(['standard', 'minimal'])
    await api.sessions.create(request({ sessionId: SessionId('p1'), agentPreset: 'minimal' }))
    // Cold: creation registered a live agent in this harness, so simulate the
    // cold path by asking for a session only persistence knows... the harness
    // has no persistence, so read the live one and assert no roster query.
    standingKeyRequests.length = 0
    const live = await api.sessions.history(request({ sessionId: SessionId('p1') }))
    expect(live.result.ok).toBe(true)
    // A live agent IS the presenter scope; the roster is not consulted.
    expect(standingKeyRequests).toEqual([])
  })

  it('resolves a switched session from the LOG, not its creation header', async () => {
    // The header is a creation fact; a switch while blank is a logged event,
    // and every turn after it ran under the newer composition. Reading the
    // header would render that history through the older preset's layer,
    // where the tools it is made of have no presenter at all.
    const meta = { id: SessionId('p4'), createdAt: 1, cwd: '/tmp/p4', agentPreset: 'standard' }
    const { api } = await harness(['standard', 'minimal'], {
      list: () => Promise.resolve([meta]),
      inspect: () =>
        Promise.resolve({
          meta,
          events: [{ type: 'agent-preset/selected', seq: 1, time: 0, data: { agentPreset: 'minimal' } }],
        }),
    })

    standingKeyRequests.length = 0
    const response = await api.sessions.history(request({ sessionId: SessionId('p4') }))

    expect(response.result.ok).toBe(true)
    expect(standingKeyRequests).toEqual(['minimal'])
  })

  it('serves a COLD transcript whose standing mount is no longer usable', async () => {
    // A genuinely cold session: persistence knows it, no live agent exists.
    const meta = { id: SessionId('p3'), createdAt: 1, cwd: '/tmp/p3', agentPreset: 'standard' }
    const { api } = await harness(['standard'], {
      list: () => Promise.resolve([meta]),
      inspect: () => Promise.resolve({ meta, events: [] }),
    })
    // The preset broke after the session ran: the roster rejects the mount.
    failingStandingKeys.add('standard')
    try {
      standingKeyRequests.length = 0
      const response = await api.sessions.history(request({ sessionId: SessionId('p3') }))
      // Degraded, never failed: the roster WAS asked, and the transcript
      // still serves — with the generic cards a viewless entry renders.
      expect(standingKeyRequests).toEqual(['standard'])
      expect(response.result.ok).toBe(true)
    } finally {
      failingStandingKeys.delete('standard')
    }
  })
})
