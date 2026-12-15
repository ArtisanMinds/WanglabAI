import { afterEach, describe, expect, it, vi } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import { checkSessionLog, SessionId } from '@deepseek-ai/dsh-session'
import { ArraySessionData } from '@deepseek-ai/dsh-session-data'
import { MemorySessionDataService } from '@deepseek-ai/dsh-agent-loop-testkit'
import SessionStore from '@deepseek-ai/dsh-session-store'
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection'
import { ConnectionAuthentication, HostConnectionService } from '@deepseek-ai/dsh-client-connection'
import { resolveBounds } from '../../src/host/config'
import { FACTS_ROUTE, watchFactsChannel } from '../../src/host/facts'
import { createTimelineState } from '../../src/host/foldState'
import { apply, inject, name } from '../../src/host/index'
import { PANEL_SERIES_ROWS, RECENT_STEP_ROWS } from '../../src/shared/panel'

const ROUTES = [
  '/api/dsh-context/detail',
  '/api/dsh-context/delta',
  '/api/dsh-context/facts',
  '/api/dsh-context/history',
  '/api/dsh-context/commands',
  '/api/dsh-context/attachment',
  '/api/dsh-context/heads',
] as const

const sid = SessionId('composition-session')
let contexts: Context[] = []

function createSession(ctx: Context) {
  const data = new ArraySessionData(checkSessionLog(sid, undefined, undefined, undefined, 'snapshot'), ctx.sessionData)
  const session = ctx.sessions.prepare(data, { mode: 'create' })
  ctx.effect(() => ctx.sessions.enter(session))
  ctx.sessions.announce(session)
  return session
}

afterEach(async () => {
  await Promise.all(contexts.splice(0).map(ctx => ctx.fiber.dispose()))
})

describe('dsh-context host composition', () => {
  it('mounts all session routes over a real current session and disposes them with the plugin', async () => {
    const ctx = new Context()
    contexts.push(ctx)
    await ctx.plugin(MemorySessionDataService)
    await ctx.plugin(SessionStore)
    await ctx.plugin(SessionProjectionRegistry)
    ctx.provide('tools', { layers: { global: { tools: { entries: () => [] } } }, register: () => () => {} } as never)
    const observeSession = vi.fn(async (id: string) => ({
      sessionId: id,
      revision: 'composition-revision',
      events: ctx.sessions.get(SessionId(id))?.snapshotEvents() ?? [],
      [Symbol.dispose]: () => {},
    }))
    ctx.provide('sessionQuery', {
      observeSession,
      listSessions: async () => [{ header: { id: sid, version: 4, createdAt: 1, isSeeded: false } }],
    } as never)
    ctx.provide('sessionPersistence', {
      stat: async () => ({ header: { id: sid, version: 4, createdAt: 1, isSeeded: false } }),
    } as never)
    new ConnectionAuthentication(ctx)
    const connection = new HostConnectionService(ctx, [])
    const fiber = await ctx.plugin({ name, inject, apply }, {})
    const session = createSession(ctx)
    session.append('turn/start', { turn: 1 })
    const steps = 256
    const requests = Array.from({ length: steps }, (_, step) => session.append('assistant/message', {
      stream: [], turn: 1, step: step + 1,
      message: {
        id: `answer-${step}` as never,
        role: 'assistant',
        content: [{ type: 'text', text: 'reply' }],
        source: { kind: 'model', provider: 'mock', model: 'mock' },
      },
    }, { surfaceOp: 'append' }).seq)
    const shared = connection.createSharedFetchHandler('/api')
    const request = (path: string, body: unknown): Promise<Response> => shared.fetch(
      new Request(`http://dsh.test${path}`, { method: 'POST', body: JSON.stringify(body), headers: { 'content-type': 'application/json' } }),
      connection.browserPeer,
    )

    const readFacts = async (parts: string[], requestsTail: number) => (await (await request('/api/dsh-context/facts', {
      sessionId: session.id, parts, window: { requestsTail },
    })).json()).value
    const panel = await readFacts(['recent'], PANEL_SERIES_ROWS)
    expect(panel.missing).toBeUndefined()
    expect(panel.parts.recent.requests.map((row: { seq: number }) => row.seq)).toEqual(requests.slice(-PANEL_SERIES_ROWS))
    const retained = await readFacts(['recent'], steps)
    expect(retained.parts.recent.requests.map((row: { seq: number }) => row.seq)).toEqual(requests.slice(-RECENT_STEP_ROWS))
    expect(observeSession).toHaveBeenCalledOnce()
    const series = await readFacts(['series'], steps)
    expect(series.missing).toBeUndefined()
    expect(series.parts.series.map((row: { seq: number }) => row.seq)).toEqual(requests)
    expect(observeSession).toHaveBeenCalledTimes(2)

    const bodies: Record<(typeof ROUTES)[number], unknown> = {
      '/api/dsh-context/detail': { sessionId: session.id },
      '/api/dsh-context/delta': { sessionId: session.id, seq: null, baseSeq: null },
      '/api/dsh-context/facts': { sessionId: session.id, parts: ['head'] },
      '/api/dsh-context/history': { sessionId: session.id, part: 'requests' },
      '/api/dsh-context/commands': { sessionId: session.id },
      '/api/dsh-context/attachment': { sessionId: session.id, attachmentId: 'missing' },
      '/api/dsh-context/heads': { ids: [session.id] },
    }
    for (const path of ROUTES) {
      const response = await request(path, bodies[path])
      expect(response.status, path).toBe(200)
      expect((await response.json()) as { ok?: boolean }, path).toHaveProperty('ok', true)
    }

    await fiber.dispose()
    for (const path of ROUTES) {
      expect((await request(path, bodies[path])).status, `${path} after dispose`).toBe(404)
    }
  })

  it.each([true, false])('serves recent rows and tooltip facts from the bounded fold when caught up is %s', async (caughtUp) => {
    const ctx = new Context()
    contexts.push(ctx)
    await ctx.plugin(MemorySessionDataService)
    await ctx.plugin(SessionStore)
    const session = createSession(ctx)
    new ConnectionAuthentication(ctx)
    const connection = new HostConnectionService(ctx, [])
    const requests = [1, 3, 5, 7].map(seq => ({
      seq, time: seq, total: 10, system: 0, tools: 0, user: 10, inject: 0, skill: 0, assistant: 0, tool: 0,
    }))
    const head = { ...createTimelineState(), requests, detailRev: 12 }
    const recent = {
      ...head,
      requests: caughtUp ? requests : requests.slice(0, -1),
      detailRev: 10,
      surface: [
        { seq: 4, cat: 'tool', tokens: 1, tool: 'read' },
        { seq: 5, cat: 'assistant', tokens: 1, calls: ['read'] },
      ] as typeof head.surface,
    }
    const detailState = vi.fn(async () => head)
    await ctx.plugin({
      name: 'test-facts-route',
      apply: scope => watchFactsChannel(scope, resolveBounds({}), {
        gates: { live: true, retain() {}, stateOf: () => head },
        detailState,
        recentState: async () => recent,
      }),
    })
    const shared = connection.createSharedFetchHandler('/api')
    const response = await shared.fetch(new Request(`http://dsh.test${FACTS_ROUTE}`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ sessionId: session.id, parts: ['recent', 'brief'], window: { requestsTail: 2 } }),
    }), connection.browserPeer)
    expect(response.status).toBe(200)
    const body = await response.json()
    expect(body.ok).toBe(true)
    expect(body.value.missing).toEqual(caughtUp ? undefined : ['recent', 'brief'])
    expect(detailState).not.toHaveBeenCalled()
    if (caughtUp) {
      expect(body.value.parts.recent.requests).toEqual(requests.slice(-2))
      expect(body.value.parts.brief).toEqual([
        { seq: 5, inputs: [{ seq: 4, cat: 'tool', tag: 'read' }], response: { seq: 5, cat: 'assistant', tag: 'read' } },
        { seq: 7, inputs: [] },
      ])
    }
  })
})
