/** Video preflight preserves Session authority and leaves video content to the native media stack. */
import { expect, it, vi } from 'vitest'
import { RemoteError } from '@deepseek-ai/dsh-client-test-runtime'
import { createVideoSourceLoader } from '../src/client/video/source.ts'
import { FILE } from './fixtures.client.ts'

function setup() {
  const stat = vi.fn<Parameters<typeof createVideoSourceLoader>[0]>().mockResolvedValue({ ok: true,
    value: { absolutePath: '/workspace/clip #1.mp4', version: 'v1', bytes: 50 * 1024 * 1024 } })
  const head = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 200 }))
  const load = createVideoSourceLoader(stat, () => 'https://preview.invalid/prefix/', head)
  const signal = new AbortController().signal
  return { stat, head, load, signal }
}

it('uses authorized absolute metadata and HEAD on the existing prefixed endpoint without reading a response body', async () => {
  const h = setup()
  const response = new Response(null, { status: 200 })
  const bytes = vi.spyOn(response, 'arrayBuffer')
  const blob = vi.spyOn(response, 'blob')
  h.head.mockResolvedValue(response)
  expect(await h.load(FILE, h.signal)).toEqual({
    url: 'https://preview.invalid/prefix/api/file?path=%2Fworkspace%2Fclip%20%231.mp4', version: 'v1',
  })
  expect(h.stat).toHaveBeenCalledExactlyOnceWith(FILE, h.signal)
  expect(h.head).toHaveBeenCalledExactlyOnceWith(expect.any(String), {
    method: 'HEAD', credentials: 'same-origin', signal: h.signal,
  })
  expect(bytes).not.toHaveBeenCalled()
  expect(blob).not.toHaveBeenCalled()
})

it.each([[413, 'tooLarge'], [401, 'forbidden'], [403, 'forbidden'], [404, 'missing'], [500, 'network']] as const)(
  'surfaces HTTP %s as %s without imposing a local size threshold', async (status, failure) => {
    const h = setup()
    h.head.mockResolvedValue(new Response(null, { status }))
    expect(await h.load(FILE, h.signal)).toEqual({ failure })
  })

it('does not contact media when Session metadata denies the file', async () => {
  const h = setup()
  h.stat.mockResolvedValue({ ok: false, error: new RemoteError('workspace-file/not-found', 'Missing', { path: FILE.path }) })
  expect(await h.load(FILE, h.signal)).toEqual({ failure: 'missing' })
  expect(h.head).not.toHaveBeenCalled()
})

it('leaves host-specific size policy to the endpoint instead of introducing a second numeric limit', async () => {
  const h = setup()
  h.stat.mockResolvedValue({ ok: true, value: { absolutePath: '/workspace/large.mp4', version: 'v1', bytes: 60 * 1024 * 1024 } })
  expect(await h.load(FILE, h.signal)).toEqual({
    url: 'https://preview.invalid/prefix/api/file?path=%2Fworkspace%2Flarge.mp4', version: 'v1',
  })
  expect(h.head).toHaveBeenCalledOnce()
})

it('rejects late metadata after cancellation without starting a media request', async () => {
  const h = setup()
  const deferred = Promise.withResolvers<Awaited<ReturnType<typeof h.stat>>>()
  h.stat.mockReturnValue(deferred.promise)
  const controller = new AbortController()
  const pending = h.load(FILE, controller.signal)
  const rejected = expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  controller.abort()
  deferred.resolve({ ok: true, value: { absolutePath: '/workspace/late.mp4', version: 'v1' } })
  await rejected
  expect(h.head).not.toHaveBeenCalled()
})
