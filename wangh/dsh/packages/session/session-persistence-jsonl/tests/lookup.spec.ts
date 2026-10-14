import { Context } from '@deepseek-ai/cordis'
import { SessionId } from '@deepseek-ai/dsh-session'
import JsonlSessionPersistence from '@deepseek-ai/dsh-session-persistence-jsonl'
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { scheduler } from 'node:timers/promises'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { meta } from '../../session-persistence/tests/contract.ts'
import { encodeSegment, logPath, projectDir, toHeaderLine } from '../src/format.ts'

const discoveryProbe = vi.hoisted(() => ({
  paths: new Set<string>(),
  active: 0,
  peak: 0,
  starts: 0,
  wait: undefined as Promise<void> | undefined,
  release: undefined as (() => void) | undefined,
  failurePath: undefined as string | undefined,
  failure: undefined as Error | undefined,
}))

vi.mock('node:fs/promises', async (importOriginal) => {
  const actual = await importOriginal<typeof import('node:fs/promises')>()
  return {
    ...actual,
    readdir: (async (...args: Parameters<typeof actual.readdir>) => {
      const path = String(args[0])
      if (!discoveryProbe.paths.has(path)) return actual.readdir(...args)
      discoveryProbe.active += 1
      discoveryProbe.starts += 1
      discoveryProbe.peak = Math.max(discoveryProbe.peak, discoveryProbe.active)
      try {
        await discoveryProbe.wait
        if (path === discoveryProbe.failurePath && discoveryProbe.failure !== undefined) {
          throw discoveryProbe.failure
        }
        return await actual.readdir(...args)
      } finally {
        discoveryProbe.active -= 1
      }
    }) as typeof actual.readdir,
  }
})

let ctx: Context
let root: string
let projects: string[]
const id = SessionId('bounded-lookup')
const missing = SessionId('missing-lookup')

async function store(cwd: string, sessionId = id): Promise<void> {
  const header = meta(sessionId, cwd)
  const path = logPath(root, cwd, sessionId, 'none')
  await mkdir(dirname(path), { recursive: true })
  await writeFile(path, JSON.stringify(toHeaderLine(header)) + '\n')
}

function pauseDiscovery(): void {
  const wait = Promise.withResolvers<undefined>()
  discoveryProbe.wait = wait.promise
  discoveryProbe.release = () => { wait.resolve(undefined) }
}

beforeEach(async () => {
  root = await mkdtemp(join(tmpdir(), 'dsh-jsonl-lookup-'))
  projects = Array.from({ length: 8 }, (_, index) => projectDir(root, `/p${index}`))
  await Promise.all(projects.map(project => mkdir(project, { recursive: true })))
  await store('/p0')
  ctx = new Context()
  await ctx.plugin(JsonlSessionPersistence, { root, compression: 'none', lookupConcurrency: 2 })
  // Complete the existing encoding admission before measuring targeted lookup scheduling.
  expect((await ctx.sessionPersistence.stat(id))?.header.id).toBe(id)
  discoveryProbe.paths = new Set(projects.flatMap(project => [
    join(project, encodeSegment(id)), join(project, encodeSegment(missing)),
  ]))
  discoveryProbe.active = 0
  discoveryProbe.peak = 0
  discoveryProbe.starts = 0
})

afterEach(async () => {
  discoveryProbe.release?.()
  await ctx.fiber.dispose()
  await rm(root, { recursive: true, force: true })
  discoveryProbe.paths.clear()
  discoveryProbe.wait = undefined
  discoveryProbe.release = undefined
  discoveryProbe.failurePath = undefined
  discoveryProbe.failure = undefined
})

describe('bounded project lookup', () => {
  it('uses the independent default listing cap while retaining its stored result', async () => {
    discoveryProbe.paths = new Set(projects)
    pauseDiscovery()
    const listed = ctx.sessionPersistence.list()
    await expect.poll(() => discoveryProbe.active).toBe(3)
    await scheduler.yield()
    expect(discoveryProbe.starts).toBe(3)
    discoveryProbe.release?.()
    expect((await listed).map(item => item.header.id)).toEqual([id])
    expect(discoveryProbe.peak).toBe(3)
    expect(discoveryProbe.starts).toBe(projects.length)
  })

  it('uses the independent default listing cap for encoding admission on a fresh backend', async () => {
    discoveryProbe.paths = new Set(projects)
    const fresh = new Context()
    try {
      await fresh.plugin(JsonlSessionPersistence, { root, compression: 'none', lookupConcurrency: 2 })
      pauseDiscovery()
      const observed = fresh.sessionPersistence.stat(id)
      await expect.poll(() => discoveryProbe.active).toBe(3)
      await scheduler.yield()
      expect(discoveryProbe.starts).toBe(3)
      discoveryProbe.release?.()
      expect((await observed)?.header.id).toBe(id)
      expect(discoveryProbe.peak).toBe(3)
      expect(discoveryProbe.starts).toBe(projects.length)
    } finally {
      discoveryProbe.release?.()
      await fresh.fiber.dispose()
    }
  })

  it('shares one I/O cap across concurrent session observations and examines every project', async () => {
    pauseDiscovery()
    const found = ctx.sessionPersistence.stat(id)
    const absent = ctx.sessionPersistence.stat(missing)
    await expect.poll(() => discoveryProbe.active).toBe(2)
    await scheduler.yield()
    expect(discoveryProbe.starts).toBe(2)
    discoveryProbe.release?.()
    expect((await found)?.header.id).toBe(id)
    expect(await absent).toBeUndefined()
    expect(discoveryProbe.peak).toBe(2)
    expect(discoveryProbe.starts).toBe(projects.length * 2)
    expect(discoveryProbe.active).toBe(0)
  })

  it('waits for active directory reads to settle before rejecting cancellation', async () => {
    pauseDiscovery()
    const abort = new AbortController()
    const reason = new Error('targeted lookup cancelled')
    const observed = ctx.sessionPersistence.stat(id, { signal: abort.signal })
    const rejected = expect(observed).rejects.toBe(reason)
    let settled = false
    void observed.then(() => { settled = true }, () => { settled = true })
    await expect.poll(() => discoveryProbe.active).toBe(2)
    abort.abort(reason)
    await scheduler.yield()
    expect(settled).toBe(false)
    discoveryProbe.release?.()
    await rejected
    expect(discoveryProbe.active).toBe(0)
    expect(discoveryProbe.starts).toBe(2)
  })

  it('propagates filesystem failure, drains sibling reads, and permits a later retry', async () => {
    pauseDiscovery()
    const reason = Object.assign(new Error('directory read failed'), { code: 'EIO' })
    discoveryProbe.failurePath = join(projects[0]!, encodeSegment(id))
    discoveryProbe.failure = reason
    const observed = ctx.sessionPersistence.stat(id)
    const rejected = expect(observed).rejects.toBe(reason)
    await expect.poll(() => discoveryProbe.active).toBe(2)
    discoveryProbe.release?.()
    await rejected
    expect(discoveryProbe.active).toBe(0)
    discoveryProbe.failure = undefined
    expect((await ctx.sessionPersistence.stat(id))?.header.id).toBe(id)
  })

  it('detects a duplicate added after a previous successful lookup', async () => {
    await store('/p7')
    await expect(ctx.sessionPersistence.stat(id)).rejects.toThrow(/appears in multiple project directories/)
  })

  it('rejects a legacy artifact added after a previous successful lookup', async () => {
    await writeFile(join(projects[7]!, encodeSegment(id) + '.jsonl'), '{}\n')
    await expect(ctx.sessionPersistence.stat(id)).rejects.toThrow(/unsupported flat-file layout/)
  })

  it('validates configurable concurrency and resolves its default', () => {
    expect(JsonlSessionPersistence.Config({ root }).lookupConcurrency).toBe(8)
    for (const lookupConcurrency of [0, -1, 1.5, 65, Infinity, NaN]) {
      expect(() => JsonlSessionPersistence.Config({ root, lookupConcurrency })).toThrow()
    }
  })
})
