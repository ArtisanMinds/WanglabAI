import { describe, expect, it, vi } from 'vitest'
import { trashWorkspaceEntries } from '../src/client/workspace-batch.ts'

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

const entries = Array.from({ length: 5 }, (_, index) => ({ path: `/work/${index}.txt`, name: `${index}.txt`, directory: false }))

describe('trashWorkspaceEntries', () => {
  it('bounds requests and reports partial failures while continuing the batch', async () => {
    const pending = new Map<string, ReturnType<typeof deferred<void>>>()
    let active = 0
    let maximum = 0
    const change = vi.fn(async (path: string): Promise<string | undefined> => {
      active += 1; maximum = Math.max(maximum, active)
      const wait = deferred<void>(); pending.set(path, wait)
      try { await wait.promise } finally { active -= 1 }
      return undefined
    })
    const result = trashWorkspaceEntries(entries, { change }, new AbortController().signal, 2)
    await vi.waitFor(() => expect(change).toHaveBeenCalledTimes(2))
    pending.get(entries[0]!.path)!.resolve()
    pending.get(entries[1]!.path)!.reject(new Error('permission denied'))
    await vi.waitFor(() => expect(change).toHaveBeenCalledTimes(4))
    pending.get(entries[2]!.path)!.resolve()
    pending.get(entries[3]!.path)!.resolve()
    await vi.waitFor(() => expect(change).toHaveBeenCalledTimes(5))
    pending.get(entries[4]!.path)!.resolve()
    const settled = await result
    expect(maximum).toBe(2)
    expect(settled.map(item => item.ok)).toEqual([true, false, true, true, true])
    expect(settled[1]?.error).toEqual(new Error('permission denied'))
  })

  it('stops scheduling remaining entries after the scope is cancelled', async () => {
    const controller = new AbortController()
    const wait = deferred<string | undefined>()
    const change = vi.fn(() => wait.promise)
    const result = trashWorkspaceEntries(entries, { change }, controller.signal, 1)
    await vi.waitFor(() => expect(change).toHaveBeenCalledTimes(1))
    controller.abort()
    wait.resolve(undefined)
    expect(await result).toEqual([])
    expect(change).toHaveBeenCalledTimes(1)
  })
})
