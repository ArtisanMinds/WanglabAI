import { afterEach, describe, expect, it } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import SessionStore from '@deepseek-ai/dsh-session'
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection'
import { ConnectionAuthentication, HostConnectionService } from '@deepseek-ai/dsh-client-connection'
import { apply, inject, name } from '../../src/host/index'

const ROUTES = [
  '/api/dsh-context/detail',
  '/api/dsh-context/delta',
  '/api/dsh-context/facts',
  '/api/dsh-context/history',
  '/api/dsh-context/commands',
  '/api/dsh-context/attachment',
  '/api/dsh-context/heads',
] as const

const sid = 'composition-session'
let contexts: Context[] = []

afterEach(async () => {
  await Promise.all(contexts.splice(0).map(ctx => ctx.fiber.dispose()))
})

describe('dsh-context host composition', () => {
  it('mounts all session routes over a real current session and disposes them with the plugin', async () => {
    const ctx = new Context()
    contexts.push(ctx)
    await ctx.plugin(SessionStore)
    await ctx.plugin(SessionProjectionRegistry)
    ctx.provide('tools', { layers: { global: { tools: { entries: () => [] } } }, register: () => () => {} } as never)
    ctx.provide('sessionQuery', {
      observeSession: async (id: string) => ({ sessionId: id, revision: 'composition-revision', events: [], [Symbol.dispose]: () => {} }),
      listSessions: async () => [{ header: { id: sid, version: 4, createdAt: 1, isSeeded: false } }],
    } as never)
    ctx.provide('sessionProjectionCache', { cachedSnapshot: () => undefined } as never)
    ctx.provide('sessionPersistence', {
      stat: async () => ({ header: { id: sid, version: 4, createdAt: 1, isSeeded: false } }),
    } as never)
    new ConnectionAuthentication(ctx)
    const connection = new HostConnectionService(ctx, [])
    const fiber = await ctx.plugin({ name, inject, apply }, {})
    const session = ctx.sessions.create(sid as never)
    const shared = connection.createSharedFetchHandler('/api')
    const request = (path: string, body: unknown): Promise<Response> => shared.fetch(
      new Request(`http://dsh.test${path}`, { method: 'POST', body: JSON.stringify(body), headers: { 'content-type': 'application/json' } }),
      connection.browserPeer,
    )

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
})
