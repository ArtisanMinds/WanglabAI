import { Context } from '@deepseek-ai/cordis'
import AgentRegistry from '@deepseek-ai/dsh-agent'
import { MessageId } from '@deepseek-ai/dsh-llm'
import SessionStore, { SessionId, type SessionEvent, type SessionHeader } from '@deepseek-ai/dsh-session'
import {
  PersistenceCoordinator,
  SessionPersistenceRevision,
  type PersistenceBackend,
  type StoredPrefix,
} from '@deepseek-ai/dsh-session-persistence'
import UserQuestionService from '@deepseek-ai/dsh-user-questions'
import { describe, expect, it, vi } from 'vitest'
import { createApiProxy } from '../src/api-proxy.ts'
import { RpcId, type RpcRequest } from '../src/api/rpc.ts'

const sessionId = SessionId('imported-history')
const events: SessionEvent[] = [
  { type: 'turn/start', seq: 0, time: 1, data: { turn: 1 } },
  { type: 'user/message', seq: 1, time: 2, surfaceOp: 'append', data: {
    id: MessageId('original-user'), role: 'user', content: [{ type: 'text', text: 'Draw this' }], source: { kind: 'user' },
  } },
  { type: 'step/start', seq: 2, time: 3, data: { turn: 1, step: 1 } },
  { type: 'assistant/message', seq: 3, time: 4, surfaceOp: 'append', data: {
    turn: 1, step: 1, message: {
      id: MessageId('original-assistant'), role: 'assistant', source: { kind: 'model', provider: 'openwebui', model: 'image-model' },
      content: [{ type: 'text', text: '![](/api/v1/files/original/content)' }],
    },
  } },
  { type: 'step/end', seq: 4, time: 5, data: { turn: 1, step: 1 } },
  { type: 'turn/end', seq: 5, time: 6, data: { turn: 1, reason: { kind: 'completed' } } },
]

type ImportRequest = { sessionId: SessionId; cwd: string; agentPreset?: string; events: SessionEvent[] }

function request(payload: Partial<ImportRequest> = {}): RpcRequest<ImportRequest> {
  return { rpcId: RpcId('import-history'), payload: { sessionId, cwd: '/tmp', events, ...payload } }
}

type HistoryStore = Map<SessionId, { meta: SessionHeader; events: SessionEvent[] }>

async function composed(store: HistoryStore = new Map()) {
  const ctx = new Context()
  await ctx.plugin(SessionStore)
  await ctx.plugin(AgentRegistry)
  await ctx.plugin(UserQuestionService)
  ctx.provide('workspaceRegistry', { list: () => [], archivedSessionIds: [] } as never)

  // Reuse the real cold-read, lazy-create, and append coordinator with atomic in-memory storage.
  const backend = {
    name: 'history-import-test',
    loadStored: vi.fn(async (id: SessionId): Promise<StoredPrefix<never> | undefined> => {
      const entry = store.get(id)
      return entry === undefined ? undefined : {
        ...structuredClone(entry), revision: SessionPersistenceRevision(JSON.stringify(entry)),
      }
    }),
    readStoredRevision: async (id: SessionId) => {
      const entry = store.get(id)
      return entry === undefined ? undefined : SessionPersistenceRevision(JSON.stringify(entry))
    },
    appendBatch: vi.fn(async (meta: SessionHeader, batch: readonly SessionEvent[]) => {
      const existing = store.get(meta.id)
      store.set(meta.id, {
        meta: structuredClone(meta),
        events: [...existing?.events ?? [], ...structuredClone(batch)],
      })
    }),
    commitRepair: vi.fn(async (_meta: SessionHeader, _marker: undefined, _closers: readonly SessionEvent[]) => {
      throw new Error('Imported history must already have balanced turns')
    }),
    list: vi.fn(async () => [...store.values()].map(entry => structuredClone(entry.meta))),
  } satisfies PersistenceBackend<never>
  const coordinator = new PersistenceCoordinator(ctx, backend)
  const persistence = {
    create: vi.fn((meta: SessionHeader) => coordinator.create(meta)),
    append: (id: SessionId, batch: readonly SessionEvent[]) => coordinator.append(id, batch),
    inspect: (id: SessionId) => coordinator.inspect(id),
    list: () => backend.list(),
    locate: () => undefined,
  }
  ctx.provide('sessionPersistence', persistence as never)
  return {
    ctx, store, backend, coordinator, persistence,
    api: createApiProxy(ctx, { cwd: '/tmp', defaultModelSelection: () => ({ provider: 'p', model: 'm' }) }),
  }
}

describe('session.importHistory', () => {
  it('serializes simultaneous imports and acknowledges only after durability without activating an Agent', async () => {
    let release!: () => void
    let started!: () => void
    const barrier = new Promise<void>(resolve => { release = resolve })
    const writing = new Promise<void>(resolve => { started = resolve })
    const { ctx, api, backend, store, persistence } = await composed()
    const append = backend.appendBatch.getMockImplementation()!
    backend.appendBatch.mockImplementationOnce(async (meta, batch) => {
      started()
      await barrier
      await append(meta, batch)
    })
    try {
      const completed: number[] = []
      const first = api.sessions.importHistory(request()).then(value => { completed.push(1); return value })
      const second = api.sessions.importHistory(request()).then(value => { completed.push(2); return value })
      await writing
      expect(completed).toEqual([])
      expect(store.size).toBe(0)
      expect(ctx.sessions.list()).toEqual([])
      expect(ctx.agents.get(sessionId)).toBeUndefined()
      release()
      for (const reply of await Promise.all([first, second])) {
        expect(reply.result).toEqual({ ok: true, value: { sessionId } })
      }
      expect(persistence.create).toHaveBeenCalledTimes(1)
      expect(backend.appendBatch).toHaveBeenCalledTimes(1)
      const durable = store.get(sessionId)!
      expect(durable.meta).toMatchObject({ id: sessionId, cwd: '/tmp', createdAt: 1 })
      expect(durable.events.slice(0, events.length)).toEqual(events)
      expect(durable.events.at(-1)?.type).toBe('session/end-seed')
      expect(ctx.sessions.list()).toEqual([])
    } finally {
      release()
      await ctx.fiber.dispose()
    }
  })

  it('reuses durable history after a worker restart and exposes it through native preparation', async () => {
    const first = await composed()
    try {
      expect((await first.api.sessions.importHistory(request())).result.ok).toBe(true)
    } finally {
      await first.ctx.fiber.dispose()
    }
    const second = await composed(first.store)
    try {
      expect((await second.api.sessions.importHistory(request())).result.ok).toBe(true)
      expect(second.persistence.create).not.toHaveBeenCalled()
      expect(second.backend.appendBatch).not.toHaveBeenCalled()
      const prepared = await second.coordinator.prepare(sessionId)
      try {
        expect(prepared.session.events).toEqual(first.store.get(sessionId)?.events)
        expect(prepared.session.deriveMessages().map(message => message.id)).toEqual(['original-user', 'original-assistant'])
      } finally {
        prepared[Symbol.dispose]()
      }
      expect(second.ctx.sessions.list()).toEqual([])
    } finally {
      await second.ctx.fiber.dispose()
    }
  })

  it('retries the exact failed append without duplicating lazy creation or accepting changed history', async () => {
    const { ctx, api, backend, persistence, store } = await composed()
    backend.appendBatch.mockRejectedValueOnce(new Error('storage offline'))
    try {
      await expect(api.sessions.importHistory(request())).rejects.toThrow('storage offline')
      expect(store.size).toBe(0)
      const changed = events.map(event => ({ ...event, time: event.time + 1 }))
      expect((await api.sessions.importHistory(request({ events: changed }))).result)
        .toMatchObject({ ok: false, error: { code: 'session-conflict' } })
      expect((await api.sessions.importHistory(request({ events: [] }))).result)
        .toMatchObject({ ok: false, error: { code: 'session-conflict' } })
      expect((await api.sessions.importHistory(request())).result.ok).toBe(true)
      expect(persistence.create).toHaveBeenCalledTimes(1)
      expect(backend.appendBatch).toHaveBeenCalledTimes(2)
      expect(backend.appendBatch.mock.calls[1]).toEqual(backend.appendBatch.mock.calls[0])
      expect(store.get(sessionId)?.events).toHaveLength(events.length + 1)
      expect(ctx.sessions.list()).toEqual([])
    } finally {
      await ctx.fiber.dispose()
    }
  })

  it('allows a queued retry to continue after the preceding import fails', async () => {
    const { ctx, api, backend, persistence } = await composed()
    backend.appendBatch.mockRejectedValueOnce(new Error('temporary write failure'))
    try {
      const first = api.sessions.importHistory(request())
      const retry = api.sessions.importHistory(request())
      await expect(first).rejects.toThrow('temporary write failure')
      expect((await retry).result.ok).toBe(true)
      expect(persistence.create).toHaveBeenCalledTimes(1)
    } finally {
      await ctx.fiber.dispose()
    }
  })

  it('rejects conflicting history, cwd, or creation preset without changing the stored record', async () => {
    const { ctx, api, backend, store } = await composed()
    try {
      expect((await api.sessions.importHistory(request())).result.ok).toBe(true)
      const original = structuredClone(store.get(sessionId))
      for (const payload of [
        { cwd: '/other' },
        { agentPreset: 'work' },
        { events: events.map(event => ({ ...event, time: event.time + 1 })) },
      ]) {
        expect((await api.sessions.importHistory(request(payload))).result)
          .toMatchObject({ ok: false, error: { code: 'session-conflict' } })
      }
      expect(store.get(sessionId)).toEqual(original)
      expect(backend.appendBatch).toHaveBeenCalledTimes(1)
    } finally {
      await ctx.fiber.dispose()
    }
  })

  it('uses one header listing for a batch of cold imports', async () => {
    const { ctx, api, backend, store } = await composed()
    try {
      const requests = Array.from({ length: 8 }, (_, i) => request({ sessionId: SessionId(`history-${i}`) }))
      const replies = await Promise.all(requests.map(value => api.sessions.importHistory(value)))
      expect(replies.every(reply => reply.result.ok)).toBe(true)
      expect(backend.list).toHaveBeenCalledTimes(1)
      expect(store.size).toBe(8)
      expect(ctx.sessions.list()).toEqual([])
    } finally {
      await ctx.fiber.dispose()
    }
  })

  it('rejects malformed native seeds before registering persistence or a live session', async () => {
    const { ctx, api, persistence } = await composed()
    try {
      await expect(api.sessions.importHistory(request({ events: [{ ...events[0]!, seq: 9 }] }))).rejects.toThrow('seq 9')
      expect(persistence.create).not.toHaveBeenCalled()
      expect(ctx.sessions.get(sessionId)).toBeUndefined()
      expect((await api.sessions.importHistory(request())).result.ok).toBe(true)
    } finally {
      await ctx.fiber.dispose()
    }
  })

  it('does not acknowledge an import when persistence is absent', async () => {
    const ctx = new Context()
    await ctx.plugin(SessionStore)
    await ctx.plugin(AgentRegistry)
    await ctx.plugin(UserQuestionService)
    const api = createApiProxy(ctx, { cwd: '/tmp', defaultModelSelection: () => ({ provider: 'p', model: 'm' }) })
    try {
      expect((await api.sessions.importHistory(request())).result)
        .toMatchObject({ ok: false, error: { code: 'internal' } })
      expect(ctx.sessions.list()).toEqual([])
    } finally {
      await ctx.fiber.dispose()
    }
  })
})
