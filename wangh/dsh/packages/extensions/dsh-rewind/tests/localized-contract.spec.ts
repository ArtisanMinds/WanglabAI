import { describe, expect, it } from 'vitest'
import { brandString } from '@deepseek-ai/dsh-brand'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { Session, type SessionId } from '@deepseek-ai/dsh-session'
import { RewindEngine } from '../src/engine.ts'
import { planRewind, RewindError } from '../src/rewind.ts'
import { createContractHandlers } from '../src/index.ts'

describe('WanglabAI rewind localization', () => {
  it('previews conversation content without a file effect', async () => {
    const session = Session.create(brandString<SessionId>('localized'))
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'hello' }], source: { kind: 'user' } }), { surfaceOp: 'append' })
    const seq = session.snapshotEvents().find(event => event.type === 'user/message')!.seq
    const preview = await new RewindEngine().preview({ session, seq })
    expect(preview.ok).toBe(true)
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'later' }], source: { kind: 'user' } }), { surfaceOp: 'append' })
    const result = await new RewindEngine().preview({ session, seq })
    expect(result).toMatchObject({ ok: true, value: { withdraw: { text: 'hello', attachments: [] } } })
  })

  it('rejects a shadowed target before any commit can be made', () => {
    const session = Session.create(brandString<SessionId>('localized-shadowed'))
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'old' }], source: { kind: 'user' } }), { surfaceOp: 'append' })
    const seq = session.snapshotEvents().find(event => event.type === 'user/message')!.seq
    expect(() => planRewind(session.snapshotEvents(), [], seq)).toThrow(RewindError)
  })

  it('rejects an invalid mode at the contract boundary', async () => {
    const health = { session: Session.create(brandString<SessionId>('contract-mode')) }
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
    const session = Session.create(brandString<SessionId>('contract-head'))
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
})
