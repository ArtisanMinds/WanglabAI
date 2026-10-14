import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { SessionId, SessionSeq, SessionLogOffset, SESSION_FORMAT_VERSION } from '@deepseek-ai/dsh-session'
import type { SessionEvent } from '@deepseek-ai/dsh-session'
import { createServer } from 'node:http'
import { describe, expect, it } from 'vitest'
import { SearchDatabase } from '../src/database.ts'
import type { IndexChanges, ObservedSession } from '../src/database.ts'

function events(count: number): SessionEvent[] {
  return Array.from({ length: count }, (_, index) => ({
    type: 'user/message', seq: SessionSeq(index), time: index, surfaceOp: 'append',
    data: createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: 'needle searchable content '.repeat(80) }] }),
  }))
}

async function observe(db: SearchDatabase, count: number): Promise<ObservedSession> {
  return await db.request({
    kind: 'observe', header: { version: SESSION_FORMAT_VERSION, id: SessionId('isolated'), createdAt: 1, isSeeded: false },
    inheritedEventCount: SessionLogOffset(0), events: events(count),
  }) as ObservedSession
}

function changes(entry: ObservedSession): IndexChanges {
  return {
    persistentDeletes: [], liveDeletes: [], liveChanges: [], mainGeneration: 1,
    persistentChanges: [{ entry, generation: 1, revision: 'revision-1' }],
  }
}

describe('isolated SQLite search', () => {
  it('serves main-thread timers and requests while the index transaction runs', async () => {
    const db = new SearchDatabase(':memory:', 'wal')
    const server = createServer((_request, response) => { response.end('ready') })
    await new Promise<void>((resolve) => { server.listen(0, '127.0.0.1', resolve) })
    const address = server.address()
    if (address === null || typeof address === 'string') throw new Error('test HTTP server has no TCP address')
    try {
      const entry = await observe(db, 20_000)
      let settled = false
      let ticks = 0
      const timer = setInterval(() => { ticks += 1 }, 5)
      const write = db.request({ kind: 'reconcile', changes: changes(entry) }).finally(() => { settled = true })
      try {
        await new Promise<void>((resolve) => { setTimeout(resolve, 50) })
        expect(settled).toBe(false)
        expect(ticks).toBeGreaterThan(2)
        const response = await fetch(`http://127.0.0.1:${address.port}/`)
        expect(await response.text()).toBe('ready')
        expect(settled).toBe(false)
        await write
        expect(await db.all('SELECT count(*) AS count FROM persisted_docs')).toEqual([{ count: 20_000 }])
      } finally {
        clearInterval(timer)
        await write
      }
    } finally {
      server.closeAllConnections()
      await new Promise<void>((resolve) => { server.close(() => { resolve() }) })
      await db.close()
    }
  }, 30_000)

  it('rolls back a transaction cancelled from the main thread and accepts subsequent work', async () => {
    const db = new SearchDatabase(':memory:', 'wal')
    try {
      const entry = await observe(db, 20_000)
      const controller = new AbortController()
      const write = db.request({ kind: 'reconcile', changes: changes(entry) }, controller.signal)
      const timer = setTimeout(() => { controller.abort() }, 25)
      try {
        await expect(write).rejects.toMatchObject({ code: 'SESSION_QUERY_ABORTED' })
      } finally {
        clearTimeout(timer)
      }
      expect(await db.all('SELECT count(*) AS count FROM persisted_docs')).toEqual([{ count: 0 }])
      expect(await db.all('SELECT global_generation FROM search_state')).toEqual([{ global_generation: 0 }])
      await expect(db.request({ kind: 'reconcile', changes: changes(entry) }))
        .rejects.toThrow('staged documents were released')
      const retry = await observe(db, 1)
      await db.request({ kind: 'reconcile', changes: changes(retry) })
      expect(await db.all('SELECT count(*) AS count FROM persisted_docs')).toEqual([{ count: 1 }])
    } finally {
      await db.close()
    }
  }, 30_000)
})
