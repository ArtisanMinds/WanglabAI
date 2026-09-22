import { describe, expect, it } from 'vitest'
import type { AssistantMessage, Context, Model, ThinkingLevelMap } from '@earendil-works/pi-ai'
import { EventStream } from '@earendil-works/pi-ai/utils/event-stream'
import { isContextOverflow } from '@earendil-works/pi-ai/utils/overflow'
import { streamSimple as google } from '@earendil-works/pi-ai/api/google-generative-ai'
import { streamSimple as vertex } from '@earendil-works/pi-ai/api/google-vertex'
import { stream as anthropic, type AnthropicOptions } from '@earendil-works/pi-ai/api/anthropic-messages'
import { transformMessages } from '@earendil-works/pi-ai/api/transform-messages'

const context: Context = { messages: [{ role: 'user', content: 'hello', timestamp: 1 }] }
const base = {
  id: 'gemini-3.1-pro-preview', name: 'Test model', provider: 'test',
  baseUrl: 'https://example.invalid/v1beta', reasoning: true,
  input: ['text'] as ['text'], cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  contextWindow: 128000, maxTokens: 1024,
}

it('drains a buffered stream in FIFO order after interleaved production', async () => {
  const stream = new EventStream<number, number>(value => value === 10_000, value => value)
  for (let index = 0; index < 5000; index++) stream.push(index)
  const values: number[] = []
  for await (const value of stream) {
    values.push(value)
    if (value === 100) for (let index = 5000; index <= 10_000; index++) stream.push(index)
  }
  expect(values).toEqual(Array.from({ length: 10_001 }, (_, index) => index))
  expect(await stream.result()).toBe(10_000)
})

it('limits bodyless status overflow recovery to Cerebras', () => {
  const response: AssistantMessage = {
    role: 'assistant', api: 'openai-completions', model: 'test', provider: 'openai',
    content: [], timestamp: 1, stopReason: 'error', errorMessage: '400 status code (no body)',
    usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
  }
  expect(isContextOverflow(response)).toBe(false)
  expect(isContextOverflow({ ...response, provider: 'cerebras' })).toBe(true)
})

describe.each(['google-generative-ai', 'google-vertex'] as const)('%s thinking map', (api) => {
  it.each([
    { effort: undefined, map: { off: null, minimal: null, low: 'low', medium: 'medium', high: 'high', xhigh: null, max: null }, expected: { thinkingLevel: 'LOW' } },
    { effort: 'medium', map: { off: null, minimal: null, low: 'low', medium: 'medium', high: 'high', xhigh: null, max: null }, expected: { includeThoughts: true, thinkingLevel: 'MEDIUM' } },
    { effort: 'high', map: { off: true, minimal: null, low: null, medium: null, high: null, xhigh: null, max: null }, expected: { thinkingBudget: 0 } },
  ] as const)('respects supported levels for $effort', async ({ effort, map, expected }) => {
    let captured: unknown
    const model = { ...base, api, thinkingLevelMap: map as ThinkingLevelMap }
    const options = {
      apiKey: 'test-only', ...(effort ? { reasoning: effort } : {}),
      onPayload: (payload: unknown) => { captured = payload; throw new Error('captured before network') },
    }
    const output = await (api === 'google-generative-ai'
      ? google(model as Model<'google-generative-ai'>, context, options)
      : vertex(model as Model<'google-vertex'>, context, options)).result()
    expect(output.errorMessage).toContain('captured before network')
    expect(captured).toMatchObject({ config: { thinkingConfig: expected } })
  })
})

it('keeps signed thinking replayable when a proxy returns a different model alias', async () => {
  const events = [
    { type: 'message_start', message: { id: 'msg-test', model: 'proxy-alias', usage: { input_tokens: 10, output_tokens: 0 } } },
    { type: 'content_block_start', index: 0, content_block: { type: 'thinking', thinking: 'reasoning', signature: 'signature' } },
    { type: 'content_block_stop', index: 0 },
    { type: 'message_delta', delta: { stop_reason: 'end_turn' }, usage: { output_tokens: 2 } },
    { type: 'message_stop' },
  ]
  const response = new Response(events.map(event => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join(''), {
    headers: { 'content-type': 'text/event-stream' },
  })
  // This fixture supplies only the SDK's streaming transport, without credentials or network.
  const client = { beta: { messages: { create: () => ({ asResponse: async () => response }) } } } as unknown as NonNullable<AnthropicOptions['client']>
  const model: Model<'anthropic-messages'> = { ...base, id: 'claude-opus-5', api: 'anthropic-messages' }
  const result = await anthropic(model, context, { client }).result()
  expect(result.model).toBe(model.id)
  expect(result.responseModel).toBe('proxy-alias')
  expect(transformMessages([...context.messages, result], model).at(-1)?.content).toEqual([
    { type: 'thinking', thinking: 'reasoning', thinkingSignature: 'signature' },
  ])
})
