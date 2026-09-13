import { describe, expect, it, vi } from 'vitest'
import { SharedReads } from '../src/client/workspaces/shared-reads.ts'
import { deferred } from './fake-api.client.ts'

describe('workspace shared reads', () => {
  it('aborts the transport after the last reader leaves and rejects late results', async () => {
    const reads = new SharedReads<string>()
    const gate = deferred<string>()
    let transportSignal: AbortSignal | undefined
    const load = vi.fn((signal: AbortSignal) => { transportSignal = signal; return gate.promise })
    const a = new AbortController()
    const b = new AbortController()
    const first = reads.read('session:file', load, a.signal)
    const second = reads.read('session:file', load, b.signal)
    await Promise.resolve()
    const firstError = expect(first).rejects.toMatchObject({ name: 'AbortError' })
    a.abort()
    await firstError
    expect(transportSignal?.aborted).toBe(false)
    const secondError = expect(second).rejects.toMatchObject({ name: 'AbortError' })
    b.abort()
    await secondError
    expect(transportSignal?.aborted).toBe(true)
    gate.resolve('old')
    await expect(reads.read('session:file', () => Promise.resolve('fresh'))).resolves.toBe('fresh')
    expect(load).toHaveBeenCalledOnce()
  })

  it('invalidates active reads on reconnect and retries failures', async () => {
    const reads = new SharedReads<string>()
    const pending = reads.read('file', () => new Promise(() => {}))
    await Promise.resolve()
    const rejected = expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    reads.clear()
    await rejected
    await expect(reads.read('file', () => Promise.reject(new Error('denied')))).rejects.toThrow('denied')
    await expect(reads.read('file', () => Promise.resolve('current'))).resolves.toBe('current')
  })
})
