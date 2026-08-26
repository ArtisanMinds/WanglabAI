import { Context } from '@deepseek-ai/cordis'
import AgentRegistry from '@deepseek-ai/dsh-agent'
import type { Agent } from '@deepseek-ai/dsh-agent'
import LlmRuntime, { createUserMessage, LlmAdapter } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions, StreamChunk } from '@deepseek-ai/dsh-llm'
import SessionStore, { SessionId } from '@deepseek-ai/dsh-session'
import UserQuestionService from '@deepseek-ai/dsh-user-questions'
import { describe, expect, it } from 'vitest'
import { createApiProxy } from '../src/api-proxy.ts'
import { RpcId } from '../src/api/rpc.ts'

class RecordingAdapter extends LlmAdapter {
  readonly requests: GenerateOptions[] = []

  constructor(
    private readonly script: readonly StreamChunk[],
    private readonly onDispatch?: () => void,
  ) {
    super()
  }

  override async * stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
    this.onDispatch?.()
    this.requests.push(options)
    yield * this.script
  }
}

class HeldAdapter extends LlmAdapter {
  override async * stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
    const signal = options.signal
    if (signal === undefined) throw new Error('expected a cancellation signal')
    await new Promise<never>((_resolve, reject) => {
      const abort = (): void => {
        reject(signal.reason instanceof Error ? signal.reason : new Error('tag generation aborted'))
      }
      if (signal.aborted) abort()
      else signal.addEventListener('abort', abort, { once: true })
    })
  }
}

const response = (text: string): StreamChunk[] => [
  { type: 'block-start', index: 0, blockType: 'text' },
  { type: 'text-delta', index: 0, text },
  { type: 'finish', reason: { kind: 'stop' } },
]

async function harness(adapter: LlmAdapter) {
  const ctx = new Context()
  await ctx.plugin(SessionStore)
  await ctx.plugin(LlmRuntime)
  await ctx.plugin(UserQuestionService)
  await ctx.plugin(AgentRegistry)
  ctx.llm.registerAdapter(['route'], adapter)
  const session = ctx.sessions.create(SessionId('tags-session'))
  session.append('turn/start', { turn: 1 })
  const message = session.append('user/message', createUserMessage({
    content: [{ type: 'text', text: '分析今日的模型搜索兼容问题' }],
    source: { kind: 'user' },
  }), { surfaceOp: 'append' })
  session.append('request/header', {
    header: { config: { provider: 'route', model: 'model' } },
    reason: 'initial',
  })
  session.append('turn/end', { turn: 1, reason: { kind: 'completed' } })
  ctx.agents.register({ id: session.id, session, status: 'idle', ctx } as Agent)
  const api = createApiProxy(ctx, {
    defaultModelSelection: () => ({ provider: 'fallback', model: 'fallback' }),
    cwd: '/tmp',
  })
  return { api, ctx, message, session }
}

describe('session.generateTags', () => {
  it('uses the exact session route, logs the request, and exposes no tools', async () => {
    let loggedAtDispatch = false
    let readSessionEvents = (): readonly { type: string }[] => []
    const adapter = new RecordingAdapter(response('{"tags":["模型搜索","兼容性"]}'), () => {
      loggedAtDispatch = readSessionEvents()
        .some(event => event.type === 'session/chat-tags-llm-request')
    })
    const { api, message, session } = await harness(adapter)
    readSessionEvents = () => session.events

    const result = await api.sessions.generateTags(
      { rpcId: RpcId('tags-1'), payload: { sessionId: session.id } },
      new AbortController().signal,
    )

    expect(result.result).toEqual({ ok: true, value: { tags: ['模型搜索', '兼容性'] } })
    expect(loggedAtDispatch).toBe(true)
    expect(adapter.requests).toHaveLength(1)
    expect(adapter.requests[0]).toMatchObject({
      provider: 'route',
      model: 'model',
      sessionId: session.id,
      purpose: 'chat-tags',
      maxTokens: 128,
    })
    expect(adapter.requests[0]?.tools).toBeUndefined()
    expect(session.events.findLast(event => event.type === 'session/chat-tags-llm-request')?.data)
      .toMatchObject({
        messageSeqs: [message.seq],
        route: { provider: 'route', model: 'model' },
        maxTokens: 128,
      })
  })

  it.each([
    ['Markdown', '```json\n{"tags":["one"]}\n```'],
    ['extra fields', '{"tags":["one"],"note":"extra"}'],
    ['duplicates', '{"tags":["One","one"]}'],
    ['too many tags', '{"tags":["one","two","three","four"]}'],
  ])('rejects %s instead of guessing a tag set', async (_case, body) => {
    const { api, session } = await harness(new RecordingAdapter(response(body)))
    const result = await api.sessions.generateTags(
      { rpcId: RpcId(`tags-invalid-${_case}`), payload: { sessionId: session.id } },
      new AbortController().signal,
    )
    expect(result.result.ok).toBe(false)
    if (!result.result.ok) expect(result.result.error.code).toBe('internal')
  })

  it('cancels the auxiliary request through the RPC signal', async () => {
    const { api, session } = await harness(new HeldAdapter())
    const controller = new AbortController()
    const result = api.sessions.generateTags(
      { rpcId: RpcId('tags-cancel'), payload: { sessionId: session.id } },
      controller.signal,
    )
    controller.abort(new Error('caller cancelled'))
    const settled = await result
    expect(settled.result.ok).toBe(false)
    if (!settled.result.ok) expect(settled.result.error.code).toBe('cancelled')
  })
})
