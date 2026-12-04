/**
 * Same-identity prompt redelivery: a carrier failure keeps the submission echo
 * and resends the identical request once a newer connection generation is
 * ready; Host failures, cancellation, and disposal end delivery.
 */

import { describe, expect, vi } from 'vitest'
import type { SessionId } from '@deepseek-ai/dsh-api-remotes/client'
import type { ConnectionGeneration } from '@deepseek-ai/dsh-client-connection/client'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { SessionSeq } from '@deepseek-ai/dsh-session/types'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import { createClientTest, webApp } from '@deepseek-ai/dsh-client-test-runtime/src/assembly/index.ts'
import type { PromptDeliveryCarrier } from '../src/client/sessions/session.ts'
import { sessionBench } from './remote/bench.client.ts'
import { err } from './remote/session.client.ts'

const API_ROSTER = webApp.closure(['@deepseek-ai/dsh-api-gateway'])
const it = createClientTest({ roster: API_ROSTER })
const SID = 'fk-s1' as SessionId
const COLD_BOOT_TIMEOUT_MS = 60_000

/** Observable generation source whose transitions the case drives explicitly. */
function carrierStub(initial: ConnectionGeneration | undefined) {
  let generation = initial
  const listeners = new Set<() => void>()
  const publish = (next: ConnectionGeneration | undefined): void => {
    generation = next
    for (const listener of [...listeners]) listener()
  }
  const carrier: PromptDeliveryCarrier = {
    generation: {
      getSnapshot: () => generation,
      subscribe: (listener) => {
        listeners.add(listener)
        return () => { listeners.delete(listener) }
      },
    },
    reconnect: vi.fn(),
  }
  return { carrier, publish, listeners }
}

const generation = (id: number): ConnectionGeneration => ({ id, host: { home: '/home/user' } })

/** Let pending Remote settlements and their continuations run. */
async function flush(): Promise<void> {
  for (let index = 0; index < 5; index++) await new Promise(resolve => setTimeout(resolve, 0))
}

describe('prompt redelivery', () => {
  it('resends the same request after the lost carrier returns and keeps the echo meanwhile', async ({ mock, start }) => {
    const { carrier, publish } = carrierStub(generation(1))
    const session = await sessionBench(mock, start, SID, { carrier })
    await session.open()
    mock.remote.session.prompt.mockImplementationOnce((request) => {
      session.projections.apply('inbox', {
        'next-turn': [createUserMessage({
          source: { kind: 'user', rpcId: request.requestId },
          content: [{ type: 'text', text: '断线时发送' }],
        })],
        'next-step': [],
      }, SessionSeq(0))
      publish(undefined)
      return Promise.reject(new Error('network down'))
    })
    const onAccept = vi.fn()
    const handle = session.beginSubmission({ mode: 'queue', text: '断线时发送', attachments: [], onAccept })
    const delivery = session.prompt([{ type: 'text', text: '断线时发送' }], 'queue', undefined, handle.requestId)
    await flush()
    expect(mock.log.requests('session/prompt')).toHaveLength(1)
    expect(session.getSnapshot().pendingSubmissions).toMatchObject([{ requestId: handle.requestId }])
    expect(onAccept).toHaveBeenCalledOnce()
    expect(carrier.reconnect).not.toHaveBeenCalled()

    publish(generation(2))
    await expect(delivery).resolves.toEqual({ ok: true, value: { accepted: true } })
    const [first, second] = mock.log.requests('session/prompt')
    expect(first).toMatchObject({ requestId: handle.requestId })
    expect(second).toEqual(first)
    expect(session.getSnapshot().promptError).toBeNull()
    expect(session.getSnapshot().pendingSubmissions).toMatchObject([{ requestId: handle.requestId }])
    expect(onAccept).toHaveBeenCalledOnce()
  }, COLD_BOOT_TIMEOUT_MS)

  it('waits for the first ready generation when the prompt was sent while disconnected', async ({ mock, start }) => {
    const { carrier, publish } = carrierStub(undefined)
    const session = await sessionBench(mock, start, SID, { carrier })
    mock.remote.session.prompt.mockImplementationOnce(() => Promise.reject(new Error('offline')))
    const delivery = session.prompt([{ type: 'text', text: '离线' }], 'queue')
    await flush()
    expect(carrier.reconnect).not.toHaveBeenCalled()
    publish(generation(1))
    await expect(delivery).resolves.toMatchObject({ ok: true })
    expect(mock.log.requests('session/prompt')).toHaveLength(2)
  })

  it('verifies a carrier that still looks ready once, then reports the repeated failure', async ({ mock, start }) => {
    const { carrier, publish } = carrierStub(generation(1))
    vi.mocked(carrier.reconnect).mockImplementation(() => { queueMicrotask(() => { publish(generation(2)) }) })
    const session = await sessionBench(mock, start, SID, { carrier })
    mock.remote.session.prompt.mockImplementation(() => Promise.reject(new Error('HTTP 502')))
    const handle = session.beginSubmission({ mode: 'queue', text: '网关错误', attachments: [] })
    const result = await session.prompt([{ type: 'text', text: '网关错误' }], 'queue', undefined, handle.requestId)
    expect(result).toMatchObject({ ok: false, error: { code: 'gateway/internal' } })
    expect(carrier.reconnect).toHaveBeenCalledTimes(1)
    expect(mock.log.requests('session/prompt')).toHaveLength(2)
    expect(session.getSnapshot()).toMatchObject({
      pendingSubmissions: [],
      promptError: { op: 'send', error: { code: 'gateway/internal' } },
    })
  })

  it('does not resend a Host rejection', async ({ mock, start }) => {
    const { carrier } = carrierStub(generation(1))
    const session = await sessionBench(mock, start, SID, { carrier })
    mock.remote.session.prompt.mockResolvedValueOnce(err(new RemoteError('session/agent-busy', 'busy', { reason: 'x' })))
    const result = await session.prompt([{ type: 'text', text: '忙' }], 'queue')
    expect(result).toMatchObject({ ok: false, error: { code: 'session/agent-busy' } })
    expect(mock.log.requests('session/prompt')).toHaveLength(1)
    expect(carrier.reconnect).not.toHaveBeenCalled()
  })

  it('ends a waiting redelivery on caller cancellation or Session disposal', async ({ mock, start }) => {
    const { carrier, publish, listeners } = carrierStub(generation(1))
    const session = await sessionBench(mock, start, SID, { carrier })
    mock.remote.session.prompt.mockImplementation(() => {
      publish(undefined)
      return Promise.reject(new Error('network down'))
    })
    const controller = new AbortController()
    const cancelled = session.prompt([{ type: 'text', text: '取消' }], 'queue', controller.signal)
    await flush()
    controller.abort()
    await expect(cancelled).resolves.toMatchObject({ ok: false, error: { code: 'gateway/internal' } })

    const disposed = session.prompt([{ type: 'text', text: '关闭' }], 'queue')
    await flush()
    await session.dispose()
    await expect(disposed).resolves.toMatchObject({ ok: false, error: { code: 'gateway/internal' } })
    expect(listeners.size).toBe(0)
    expect(mock.log.requests('session/prompt')).toHaveLength(2)
  })
})
