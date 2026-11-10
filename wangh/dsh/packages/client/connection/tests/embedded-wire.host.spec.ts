/** Embedded browser requests explicitly name the wire spoken by their loaded bytes. */
import { afterEach, expect, it, vi } from 'vitest'
import { createWebConnectionRpc } from '../src/client/rpc.ts'

afterEach(() => { vi.unstubAllGlobals() })

it.each([false, true])('negotiates rc1 only for the embedded browser (%s)', async embedded => {
  vi.stubGlobal('__DSH_EMBEDDED__', embedded)
  const rpc = createWebConnectionRpc(async (_url, init) => {
    const headers = new Headers(init.headers)
    expect(headers.get('X-Wanglab-DSH-Wire')).toBe(embedded ? 'rc1' : null)
    const request = JSON.parse(String(init.body))
    return Response.json({ type: 'server-response', rpcId: request.rpcId, result: { ok: true, value: 'read' } })
  })
  await expect(rpc.call('/api', 'session/projections', { args: { request: { sessionId: 'fixture' } } }))
    .resolves.toEqual({ ok: true, value: 'read' })
})
