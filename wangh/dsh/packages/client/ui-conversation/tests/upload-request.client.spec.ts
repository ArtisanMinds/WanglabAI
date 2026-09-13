// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { uploadRequest } from '../src/client/upload-request.ts'

const NativeURL = URL
const created: FakeWorker[] = []
const revoked = vi.fn()
class FakeWorker {
  onmessage: ((event: MessageEvent) => void) | null = null
  onerror: (() => void) | null = null
  postMessage = vi.fn()
  terminate = vi.fn()
  constructor() { created.push(this) }
}

beforeEach(() => {
  created.length = 0
  revoked.mockClear()
  vi.stubGlobal('Worker', FakeWorker)
  vi.stubGlobal('URL', class extends NativeURL {
    static override createObjectURL(): string { return 'blob:upload-worker' }
    static override revokeObjectURL = revoked
  })
})
afterEach(() => { vi.unstubAllGlobals() })

describe('background file uploads', () => {
  it('transfers the original file off the main thread and releases the worker on completion', async () => {
    const file = new File([new Uint8Array(1024 * 1024)], 'data.csv', { type: 'text/csv' })
    const progress = vi.fn()
    const result = uploadRequest('/upload', file, undefined, progress)
    const worker = created[0]!
    expect(worker.postMessage).toHaveBeenCalledWith({ url: new NativeURL('/upload', location.href).href, file })
    worker.onmessage?.(new MessageEvent('message', { data: { kind: 'progress', loaded: 1, total: 2 } }))
    expect(progress).toHaveBeenCalledWith(file.size / 2, file.size)
    worker.onmessage?.(new MessageEvent('message', { data: { kind: 'complete', status: 200, statusText: 'OK', contentType: 'application/json', body: '{"id":"file"}' } }))
    expect(await (await result).json()).toEqual({ id: 'file' })
    expect(worker.terminate).toHaveBeenCalledOnce()
    expect(revoked).toHaveBeenCalledWith('blob:upload-worker')
  })

  it('cancels the worker and prevents late upload events from attaching a file', async () => {
    const controller = new AbortController()
    const file = new File([new Uint8Array(1024 * 1024)], 'data.csv')
    const result = uploadRequest('/upload', file, controller.signal)
    const rejected = expect(result).rejects.toMatchObject({ name: 'AbortError' })
    controller.abort()
    await rejected
    expect(created[0]!.terminate).toHaveBeenCalledOnce()
    expect(created[0]!.onmessage).toBeNull()
  })

  it('keeps small-file uploads on the existing asynchronous carrier', async () => {
    const fetch = vi.fn(() => Promise.resolve(new Response('{}', { status: 200 })))
    vi.stubGlobal('fetch', fetch)
    await uploadRequest('/upload', new File(['small'], 'small.txt'))
    expect(created).toHaveLength(0)
    expect(fetch).toHaveBeenCalledOnce()
  })
})
