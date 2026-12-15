import { describe, expect, it } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import { MemorySessionDataService } from '@deepseek-ai/dsh-agent-loop-testkit'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { checkSessionLog, SessionId } from '@deepseek-ai/dsh-session'
import { ArraySessionData } from '@deepseek-ai/dsh-session-data'
import { Session } from '@deepseek-ai/dsh-session-store'
import { RewindEngine } from '../src/engine.ts'
import { planRewind, RewindError } from '../src/rewind.ts'
import { apply, createContractHandlers } from '../src/index.ts'

const sessionData = new MemorySessionDataService(new Context())

function newSession(id: string): Session {
  const data = new ArraySessionData(checkSessionLog(SessionId(id), undefined, undefined, undefined, 'snapshot'), sessionData)
  return Session.fromData(data, { mode: 'create' })
}

describe('WanglabAI rewind localization', () => {
  it('resumes a stored chat for rewind and rejects a missing session without changing history', async () => {
    const session = newSession('retired')
    const message = createUserMessage({ content: [{ type: 'text', text: 'original' }], source: { kind: 'user' } })
    session.append('user/message', message, { surfaceOp: 'append' })
    const routes = new Map<string, (req: Request) => Promise<Response>>()
    const controller = {
      resolveAgent: async (id: string) => id === session.id
        ? { agent: { session, status: 'idle', inbox: { nextStep: [] } } }
        : { error: { code: 'session/not-found' } },
    }
    const scope = {
      connection: { fetch: { register: ({ path, fetch }: { path: string; fetch: (req: Request) => Promise<Response> }) => routes.set(path, fetch) } },
      get: (name: string) => name === 'sessionController' ? controller : { get: () => undefined },
      effect: (setup: () => void) => setup(),
    }
    apply({ inject: (_keys: string[], setup: (ctx: typeof scope) => void) => setup(scope) } as unknown as Context)
    const post = (path: string, fields: Record<string, unknown>) => routes.get('/api/dsh-rewind/' + path)!(
      new Request('http://dsh/api/dsh-rewind/' + path, {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ sessionId: session.id, ...fields }),
      }))
    const missing = await post('v1/preview', { sessionId: 'missing', messageId: message.id })
    expect(missing.status).toBe(404)
    expect(await missing.json()).toMatchObject({ error: { code: 'session-not-found' } })
    expect((await (await post('candidates', {})).json()).value.candidates).toHaveLength(1)
    const preview = await post('v1/preview', { messageId: message.id })
    expect(preview.status).toBe(200)
    const { value } = await preview.json()
    expect(value.withdraw.text).toBe('original')
    expect(session.snapshotEvents()).toHaveLength(1)
    const result = await post('v1/commit', { messageId: message.id, headSeq: value.headSeq, mode: 'conversation' })
    expect(result.status).toBe(200)
    expect(session.surface.nodes).toEqual([1])
  })

  it('previews conversation content without a file effect', async () => {
    const session = newSession('localized')
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'hello' }], source: { kind: 'user' } }), { surfaceOp: 'append' })
    const seq = session.snapshotEvents().find(event => event.type === 'user/message')!.seq
    const preview = await new RewindEngine().preview({ session, seq })
    expect(preview.ok).toBe(true)
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'later' }], source: { kind: 'user' } }), { surfaceOp: 'append' })
    const result = await new RewindEngine().preview({ session, seq })
    expect(result).toMatchObject({ ok: true, value: { withdraw: { text: 'hello', attachments: [] } } })
  })

  it('rejects a shadowed target before any commit can be made', () => {
    const session = newSession('localized-shadowed')
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'old' }], source: { kind: 'user' } }), { surfaceOp: 'append' })
    const seq = session.snapshotEvents().find(event => event.type === 'user/message')!.seq
    expect(() => planRewind(session.snapshotEvents(), [], seq)).toThrow(RewindError)
  })

  it('rejects an invalid mode at the contract boundary', async () => {
    const health = { session: newSession('contract-mode') }
    const handlers = createContractHandlers({
      engine: new RewindEngine(),
      resolveAgent: async () => health as never,
      logError: () => {},
    })
    const response = await handlers.commit(new Request('http://dsh/api/dsh-rewind/v1/commit', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ sessionId: 'contract-mode', seq: 1, headSeq: 0, mode: 'both' }),
    }))
    expect(response.status).toBe(400)
    expect(await response.json()).toMatchObject({ ok: false, error: { code: 'bad-request' } })
  })

  it('rejects a commit when its previewed session head is stale', async () => {
    const session = newSession('contract-head')
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'hello' }], source: { kind: 'user' } }), { surfaceOp: 'append' })
    const seq = session.snapshotEvents().find(event => event.type === 'user/message')!.seq
    const preview = await new RewindEngine().preview({ session, seq })
    expect(preview.ok).toBe(true)
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'later' }], source: { kind: 'user' } }), { surfaceOp: 'append' })
    const agent = { session, status: 'idle', inbox: { nextStep: [] } }
    const handlers = createContractHandlers({
      engine: new RewindEngine(),
      resolveAgent: async () => agent as never,
      logError: () => {},
    })
    const response = await handlers.commit(new Request('http://dsh/api/dsh-rewind/v1/commit', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ sessionId: 'contract-head', seq, headSeq: preview.ok ? preview.value.headSeq : -1, mode: 'conversation' }),
    }))
    expect(response.status).toBe(409)
    expect(await response.json()).toMatchObject({ ok: false, error: { code: 'head-changed' } })
    expect(session.surface.nodes).toHaveLength(2)
  })

  it('previews and commits a durable user action addressed by message id', async () => {
    const session = newSession('contract-message-id')
    const message = createUserMessage({ content: [{ type: 'text', text: 'hello' }], source: { kind: 'user' } })
    session.append('user/message', message, { surfaceOp: 'append' })
    const agent = { session, status: 'idle', inbox: { nextStep: [] } }
    const handlers = createContractHandlers({
      engine: new RewindEngine(),
      resolveAgent: async () => agent as never,
      logError: () => {},
    })
    const post = (operation: 'preview' | 'commit', payload: Record<string, unknown>): Request =>
      new Request(`http://dsh/api/dsh-rewind/v1/${operation}`, {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ sessionId: session.id, ...payload }),
      })
    const preview = await handlers.preview(post('preview', { messageId: message.id }))
    expect(preview.status).toBe(200)
    const body = await preview.json()
    expect(body).toMatchObject({ ok: true, value: { withdraw: { text: 'hello' } } })

    const result = await handlers.commit(post('commit', {
      messageId: message.id, headSeq: body.value.headSeq, mode: 'conversation',
    }))
    expect(result.status).toBe(200)
    expect(await result.json()).toEqual({ ok: true, value: { conversation: { rewound: true } } })
    expect(session.snapshotEvents()).toHaveLength(2)
    expect(session.surface.nodes).toEqual([1])
  })
})
