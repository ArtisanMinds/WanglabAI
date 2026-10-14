import { afterEach, describe, expect, it, onTestFinished } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import LlmRuntime from '@deepseek-ai/dsh-llm'
import { PiAiAdapter } from '../src/adapter.ts'
import { resolveProfiles } from '../src/config.ts'
import { memoryAuth } from './auth-double.ts'
import { assemble } from './assemble.ts'
import { closeMockServers, mockServer } from './mock-server.ts'

afterEach(closeMockServers)

const provider = 'responses-gateway'
const model = 'test-model'
const message = {
  id: 'msg-answer', type: 'message', role: 'assistant',
  content: [{ type: 'output_text', text: 'Answer' }],
}
const textEvents = [
  { type: 'response.output_item.added', output_index: 0, item: { ...message, content: [] } },
  { type: 'response.content_part.added', output_index: 0, content_index: 0, part: { type: 'output_text', text: '' } },
  { type: 'response.output_text.delta', output_index: 0, content_index: 0, delta: 'Answer' },
  { type: 'response.output_item.done', output_index: 0, item: message },
].map(event => JSON.stringify(event))
const usage = {
  input_tokens: 12, output_tokens: 3, total_tokens: 15,
  input_tokens_details: { cached_tokens: 5 },
}

async function harness(baseURL: string): Promise<Context> {
  const profiles = resolveProfiles({ [provider]: {
    api: 'openai-responses', baseURL, streamIdleTimeoutMs: 500,
    models: [{ id: model, contextWindow: 1000, maxTokens: 100 }],
  } })
  const ctx = new Context()
  onTestFinished(async () => { await ctx.fiber.dispose() })
  await ctx.plugin(LlmRuntime)
  ctx.llm.registerAdapter([provider], new PiAiAdapter({
    profiles: () => profiles, resolveApiKey: async () => 'test-key', auth: memoryAuth(),
  }))
  return ctx
}

describe('Responses stream settlement', () => {
  it.each([
    ['completed', undefined, { kind: 'stop' }],
    ['incomplete', { reason: 'max_output_tokens' }, { kind: 'max-tokens' }],
  ])('settles %s with exact usage before the HTTP body closes', async (status, incompleteDetails, finish) => {
    const server = await mockServer([{ events: [...textEvents, JSON.stringify({
      type: `response.${status}`,
      response: { id: 'resp-answer', status, output: [message], usage, incomplete_details: incompleteDetails },
    })], holdOpen: true }])
    const result = await assemble(await harness(server.url), { provider, model, messages: [] })
    expect(result.finish).toEqual(finish)
    expect(result.message.content).toEqual([{ type: 'text', text: 'Answer' }])
    expect(result.usage).toEqual({ inputTokens: 7, cacheReadTokens: 5, outputTokens: 3, totalTokens: 15 })
    await server.responseClosed
    expect(server.closedResponses).toBe(1)
    expect(server.requests).toHaveLength(1)
  })

  it.each([
    { type: 'response.failed', response: { status: 'failed', error: { code: 'server_error', message: 'Service unavailable' } } },
    { type: 'error', code: 'server_error', message: 'Service unavailable' },
  ])('settles $type as its provider error without waiting for EOF', async (terminal) => {
    const server = await mockServer([{ events: [...textEvents, JSON.stringify(terminal)], holdOpen: true }])
    const result = await assemble(await harness(server.url), { provider, model, messages: [] })
    expect(result.finish).toMatchObject({ kind: 'error', failure: { code: 'SERVER' } })
    await server.responseClosed
    expect(server.requests).toHaveLength(1)
  })

  it('keeps streamed tool argument fragments until the completed terminal response', async () => {
    const tool = { type: 'function_call', id: 'fc-one', call_id: 'call-one', name: 'lookup', arguments: '{"key":"value"}' }
    const server = await mockServer([{ events: [
      { type: 'response.output_item.added', output_index: 0, item: { ...tool, arguments: '' } },
      { type: 'response.function_call_arguments.delta', output_index: 0, delta: '{"key":' },
      { type: 'response.function_call_arguments.delta', output_index: 0, delta: '"value"}' },
      { type: 'response.output_item.done', output_index: 0, item: tool },
      { type: 'response.completed', response: { id: 'resp-tool', status: 'completed', output: [tool], usage } },
    ].map(event => JSON.stringify(event)), holdOpen: true }])
    const result = await assemble(await harness(server.url), { provider, model, messages: [] })
    expect(result.finish).toEqual({ kind: 'tool-calls' })
    expect(result.message.content).toEqual([{ type: 'tool-call', id: 'call-one|fc-one', name: 'lookup', arguments: '{"key":"value"}' }])
    expect(result.usage).toEqual({ inputTokens: 7, cacheReadTokens: 5, outputTokens: 3, totalTokens: 15 })
    await server.responseClosed
    expect(server.requests).toHaveLength(1)
  })

  it.each([
    { tail: [] },
    { tail: ['{"type":"response.completed","response":'] },
  ])('rejects EOF before a complete terminal response despite the completed text block: $tail', async ({ tail }) => {
    const server = await mockServer([{ events: [...textEvents, ...tail] }])
    const result = await assemble(await harness(server.url), { provider, model, messages: [] })
    expect(result.finish.kind).toBe('error')
    expect(result.usage?.outputTokens ?? 0).toBe(0)
    expect(server.requests).toHaveLength(1)
  })

  it('keeps waiting after a completed text block until the configured stream idle timeout', async () => {
    const server = await mockServer([{ events: textEvents, holdOpen: true }])
    const result = await assemble(await harness(server.url), { provider, model, messages: [] })
    expect(result.finish).toMatchObject({ kind: 'error', failure: { code: 'TIMEOUT' } })
    await server.responseClosed
    expect(server.requests).toHaveLength(1)
  })
})
