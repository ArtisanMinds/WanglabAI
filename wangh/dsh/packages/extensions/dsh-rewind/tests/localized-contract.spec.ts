import { describe, expect, it } from 'vitest'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { checkSessionLog, SessionId } from '@deepseek-ai/dsh-session'
import { ArraySessionData } from '@deepseek-ai/dsh-session-data'
import { Session } from '@deepseek-ai/dsh-session-store'
import { RewindEngine } from '../src/engine.ts'
import { planRewind, RewindError } from '../src/rewind.ts'
import { createContractHandlers } from '../src/index.ts'

function newSession(id: string): Session {
  const data = new ArraySessionData(checkSessionLog(SessionId(id), undefined, undefined, undefined, 'snapshot'))
  return Session.fromData(data, { mode: 'create' })
}

describe('WanglabAI rewind localization', () => {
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
      agents: () => ({ get: () => health as never }),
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
      agents: () => ({ get: () => agent as never }),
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
      agents: () => ({ get: () => agent as never }),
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
