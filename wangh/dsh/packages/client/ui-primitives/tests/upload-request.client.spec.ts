// @vitest-environment jsdom
/** Preconditions must survive each established upload carrier. */
import { afterEach, expect, it, vi } from 'vitest'
import { uploadRequest } from '../src/client/upload-request.ts'

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

it('retains If-Match on the original small-file fetch request', async () => {
  const fetch = vi.fn(async () => new Response(null, { headers: { ETag: '"next"' } }))
  vi.stubGlobal('fetch', fetch)
  const result = await uploadRequest('/upload', new File(['contents'], 'sheet.xlsx'), undefined, undefined, { 'If-Match': '"source"' })
  const request = fetch.mock.calls[0] as unknown as [string, RequestInit]
  expect(new Headers(request[1].headers).get('If-Match')).toBe('"source"')
  expect((request[1].body as FormData).get('file')).toBeInstanceOf(File)
  expect(result.headers.get('ETag')).toBe('"next"')
})

it('retains preconditions and ETag when progress uses the established XHR carrier', async () => {
  let xhr!: { headers: Record<string, string>; onload: () => void }
  vi.stubGlobal('XMLHttpRequest', class {
    upload = {}
    headers: Record<string, string> = {}
    status = 200
    statusText = 'OK'
    responseText = '{}'
    onload = () => {}
    constructor() { xhr = this }
    open() {}
    setRequestHeader(name: string, value: string) { this.headers[name] = value }
    getResponseHeader(name: string) { return name === 'ETag' ? '"next"' : 'application/json' }
    send() { queueMicrotask(() => this.onload()) }
  })
  const result = await uploadRequest('/upload', new File(['contents'], 'sheet.xlsx'), undefined, vi.fn(), { 'If-Match': '"source"' })
  expect(xhr.headers['if-match']).toBe('"source"')
  expect(result.headers.get('ETag')).toBe('"next"')
})

it('sends preconditions to the background worker and retains its response ETag', async () => {
  let posted!: { headers: Record<string, string> }
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:upload')
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  vi.stubGlobal('Worker', class {
    onmessage: ((event: MessageEvent) => void) | null = null
    onerror = null
    terminate() {}
    postMessage(message: { headers: Record<string, string> }) {
      posted = message
      queueMicrotask(() => { this.onmessage?.({ data: { kind: 'complete', status: 200, statusText: 'OK', contentType: 'application/json', body: '{}', etag: '"next"' } } as MessageEvent) })
    }
  })
  const result = await uploadRequest('/upload', new File([new Uint8Array(1024 * 1024)], 'sheet.xlsx'), undefined, undefined, { 'If-Match': '"source"' })
  expect(posted.headers['if-match']).toBe('"source"')
  expect(result.headers.get('ETag')).toBe('"next"')
})
