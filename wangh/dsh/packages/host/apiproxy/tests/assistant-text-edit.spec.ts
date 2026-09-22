import { describe, expect, it, vi } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import SessionStore, { Session, SessionId } from '@deepseek-ai/dsh-session'
import AgentRegistry, { type Agent } from '@deepseek-ai/dsh-agent'
import UserQuestionService from '@deepseek-ai/dsh-user-questions'
import { createMessage, createUserMessage } from '@deepseek-ai/dsh-llm'
import { inheritAssistantTextEdits, saveAssistantText } from '../src/assistant-text-edit.ts'
import { createApiProxy } from '../src/api-proxy.ts'
import { InProcessApiClient } from '../src/fetch/client.ts'
import { toFetchHandler } from '../src/fetch/handler.ts'

function fixture() {
  const session = Session.create(SessionId('code-edit'))
  session.append('turn/start', { turn: 1 })
  const prompt = session.append('user/message', createUserMessage({
    content: [{ type: 'text', text: 'Write code' }], source: { kind: 'user' },
  }), { surfaceOp: 'append' })
  session.append('step/start', { turn: 1, step: 1 })
  const response = session.append('assistant/message', {
    turn: 1, step: 1,
    message: createMessage({ role: 'assistant', source: { kind: 'model', provider: 'mock', model: 'mock', replayState: { responseId: 'original-response' } },
      content: [{ type: 'reasoning', text: 'Keep reasoning' }, { type: 'text', text: '```js\nconst x = 1\n```' }],
    }),
    usage: { inputTokens: 20, outputTokens: 10 },
  }, { surfaceOp: 'append' })
  session.append('step/end', { turn: 1, step: 1 })
  session.append('turn/end', { turn: 1, reason: { kind: 'completed' } })
  const edit = { sessionId: session.id, messageSeq: response.seq, blockIndex: 1,
    beforeText: '```js\nconst x = 1\n```', text: '```js\nconst x = 2\n```' }
  return { session, prompt, response, edit }
}

describe('saving assistant code into the current conversation', () => {
  it('round trips through the native HTTP schemas, flushes accepted edits, and rejects a running response', async () => {
    const { session: original, edit } = fixture()
    const ctx = new Context()
    await ctx.plugin(SessionStore)
    await ctx.plugin(AgentRegistry)
    await ctx.plugin(UserQuestionService)
    const session = ctx.sessions.create(original.id, { seed: [...original.events], meta: { cwd: '/workspace' } })
    const agent = { id: session.id, session, status: 'idle', ctx } as Agent
    ctx.agents.register(agent)
    const flush = vi.spyOn(ctx.sessions, 'flush')
    const client = new InProcessApiClient(toFetchHandler(createApiProxy(ctx, {
      defaultModelSelection: () => ({ provider: 'mock', model: 'mock' }), cwd: '/workspace',
    })))
    try {
      expect((await client.sessions.editAssistantText(edit)).result).toMatchObject({ ok: true, value: { text: edit.text } })
      expect(flush).toHaveBeenCalledWith(session)
      expect((await client.sessions.editAssistantText({ ...edit, text: 'stale' })).result)
        .toMatchObject({ ok: false, error: { code: 'message-conflict' } })
      expect((await client.sessions.editAssistantText({ ...edit, messageSeq: -1 })).result)
        .toMatchObject({ ok: false, error: { code: 'bad-request' } })
      Object.assign(agent, { status: 'running' })
      expect((await client.sessions.editAssistantText({ ...edit, beforeText: edit.text, text: 'busy' })).result)
        .toMatchObject({ ok: false, error: { code: 'agent-busy' } })
      expect(flush).toHaveBeenCalledTimes(1)
    } finally {
      await ctx.fiber.dispose()
    }
  })

  it('survives a reload and updates model context without changing original usage or starting a turn', () => {
    const { session, response, edit } = fixture()
    const original = structuredClone(response)
    session.deriveMessages()
    expect(saveAssistantText(session, edit).ok).toBe(true)
    expect(session.events[response.seq]).toEqual(original)
    expect(session.events.filter(event => event.type === 'turn/start')).toHaveLength(1)
    expect(session.events.filter(event => event.type === 'assistant/message' && event.data.usage !== undefined)).toHaveLength(1)
    const restored = Session.create(SessionId('reloaded'), session.events)
    expect(restored.deriveMessages().at(-1)?.content).toEqual([
      { type: 'reasoning', text: 'Keep reasoning' }, { type: 'text', text: edit.text },
    ])
    expect(restored.deriveMessages().at(-1)?.source).toEqual({ kind: 'model', provider: 'mock', model: 'mock' })
  })

  it('rejects stale writers and makes successful retry requests idempotent', () => {
    const { session, edit } = fixture()
    const first = saveAssistantText(session, edit)
    const count = session.seq
    expect(saveAssistantText(session, edit)).toEqual(first)
    expect(session.seq).toBe(count)
    expect(saveAssistantText(session, { ...edit, text: 'stale overwrite' })).toEqual({ ok: false, code: 'message-conflict' })
    expect(saveAssistantText(session, { ...edit, beforeText: edit.text, text: 'next revision' }).ok).toBe(true)
    expect(session.deriveMessages().at(-1)?.content.at(-1)).toEqual({ type: 'text', text: 'next revision' })
  })

  it('inherits later code corrections when branching at an earlier turn without sharing subsequent edits', () => {
    const { session, edit } = fixture()
    const seedLength = session.events.length
    session.append('turn/start', { turn: 2 })
    session.append('turn/end', { turn: 2, reason: { kind: 'completed' } })
    expect(saveAssistantText(session, edit).ok).toBe(true)
    const seed = session.events.slice(0, seedLength)
    const child = Session.create(SessionId('branch'), seed)
    inheritAssistantTextEdits(child, session.events, seedLength)
    expect(child.events.slice(0, seedLength)).toEqual(seed)
    expect(child.deriveMessages().at(-1)?.content.at(-1)).toEqual({ type: 'text', text: edit.text })
    expect(child.events.filter(event => event.type === 'turn/start')).toHaveLength(1)
    expect(saveAssistantText(child, { ...edit, beforeText: edit.text, text: 'branch-only change' }).ok).toBe(true)
    expect(session.deriveMessages().at(-1)?.content.at(-1)).toEqual({ type: 'text', text: edit.text })
  })

  it('keeps already compacted history out of the model context when its code is edited', () => {
    const { session, prompt, response, edit } = fixture()
    session.append('user/message', createUserMessage({ content: [{ type: 'text', text: 'Summary' }], source: { kind: 'user' } }), {
      surfaceOp: { op: 'replace', start: prompt.seq, end: response.seq }, sourceEventSeqs: [prompt.seq, response.seq],
    })
    const history = session.deriveMessages()
    expect(saveAssistantText(session, edit).ok).toBe(true)
    expect(session.deriveMessages()).toEqual(history)
    expect(session.events.at(-1)?.type).toBe('assistant/text-edit')
  })

  it('cannot edit another role or rewrite reasoning through the text endpoint', () => {
    const { session, prompt, response, edit } = fixture()
    expect(saveAssistantText(session, { ...edit, messageSeq: prompt.seq }).ok).toBe(false)
    expect(saveAssistantText(session, { ...edit, blockIndex: 0 }).ok).toBe(false)
    expect(() => session.append('assistant/text-edit', {
      turn: 1, step: 1, messageSeq: response.seq,
      message: { ...response.data.message, content: [{ type: 'text', text: 'replace reasoning' }] },
    })).toThrow('only existing text blocks')
  })
})
