import { afterEach, describe, expect, it } from 'vitest'
import type { AssistantMessageEvent, Model } from '@earendil-works/pi-ai'
import { stream as streamCompletions } from '@earendil-works/pi-ai/api/openai-completions'
import { stream as streamResponses } from '@earendil-works/pi-ai/api/openai-responses'
import { stream as streamAnthropic, type AnthropicOptions } from '@earendil-works/pi-ai/api/anthropic-messages'
import { closeMockServers, mockServer } from './mock-server.ts'

afterEach(closeMockServers)

/** A write call whose arguments arrive in many small deltas. */
const args = { file_path: 'notes.md', content: 'x'.repeat(2048) }
const argsJson = JSON.stringify(args)
const fragments = argsJson.match(/.{1,7}/gs) ?? []

function model<A extends 'openai-completions' | 'openai-responses'>(api: A, baseUrl: string): Model<A> {
  return {
    id: 'm', name: 'm', api, provider: 'test', baseUrl, reasoning: false, input: ['text'],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }, contextWindow: 8192, maxTokens: 1024,
  }
}

/** The arguments each `toolcall_delta` partial carries, and the finalized arguments. */
async function collect(events: AsyncIterable<AssistantMessageEvent>): Promise<{ partials: unknown[]; final: unknown }> {
  const partials: unknown[] = []
  let final: unknown
  for await (const event of events) {
    if (event.type === 'toolcall_delta' && event.delta.length > 0) {
      const block = event.partial.content[event.contentIndex]
      partials.push(block?.type === 'toolCall' ? block.arguments : undefined)
    } else if (event.type === 'toolcall_end') {
      final = event.toolCall.arguments
    } else if (event.type === 'error') {
      throw new Error(event.error.errorMessage)
    }
  }
  return { partials, final }
}

const context = { messages: [{ role: 'user' as const, content: 'hi', timestamp: 0 }] }

it('anthropic accumulates fragments and parses the completed tool', async () => {
  const events = [
    { type: 'message_start', message: { id: 'msg-test', model: 'proxy-alias', usage: { input_tokens: 10, output_tokens: 0 } } },
    { type: 'content_block_start', index: 0, content_block: { type: 'tool_use', id: 'call_1', name: 'write', input: {} } },
    ...fragments.map(fragment => ({ type: 'content_block_delta', index: 0, delta: { type: 'input_json_delta', partial_json: fragment } })),
    { type: 'content_block_stop', index: 0 },
    { type: 'message_delta', delta: { stop_reason: 'tool_use' }, usage: { output_tokens: 20 } },
    { type: 'message_stop' },
  ]
  const response = new Response(events.map(event => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join(''), {
    headers: { 'content-type': 'text/event-stream' },
  })
  const client = {
    beta: { messages: { create: () => ({ asResponse: async () => response }) } },
  } as unknown as NonNullable<AnthropicOptions['client']>
  const target: Model<'anthropic-messages'> = {
    ...model('openai-completions', 'https://example.invalid'), api: 'anthropic-messages', id: 'claude-opus-5',
  }
  const { partials, final } = await collect(streamAnthropic(target, context, { client }))
  expect(partials).toHaveLength(fragments.length)
  expect(partials.every(partial => JSON.stringify(partial) === '{}')).toBe(true)
  expect(final).toEqual(args)
})

it.each(['openai-completions', 'openai-responses'] as const)('%s aborts partial arguments', async (api) => {
  const events = api === 'openai-completions' ? [
    JSON.stringify({ choices: [{
      delta: {
        role: 'assistant',
        tool_calls: [{ index: 0, id: 'call_1', type: 'function', function: { name: 'write', arguments: '' } }],
      },
      index: 0, finish_reason: null,
    }] }),
    ...fragments.slice(0, 5).map(fragment => JSON.stringify({ choices: [{
      delta: { tool_calls: [{ index: 0, function: { arguments: fragment } }] }, index: 0, finish_reason: null,
    }] })),
  ] : [
    '{"type":"response.created","response":{"id":"resp_1"}}',
    JSON.stringify({
      type: 'response.output_item.added', output_index: 0,
      item: { type: 'function_call', call_id: 'call_1', id: 'fc_1', name: 'write', arguments: '' },
    }),
    ...fragments.slice(0, 5).map(fragment => JSON.stringify({
      type: 'response.function_call_arguments.delta', output_index: 0, delta: fragment,
    })),
  ]
  const server = await mockServer([{ events, delayMs: 5 }])
  const controller = new AbortController()
  const options = { apiKey: 'test-key', signal: controller.signal }
  const stream = api === 'openai-completions'
    ? streamCompletions(model(api, server.url), context, options)
    : streamResponses(model(api, server.url), context, options)
  let succeeded = false
  let aborted = false
  for await (const event of stream) {
    if (event.type === 'toolcall_delta' && event.delta.length > 0) controller.abort()
    if (event.type === 'done') succeeded = true
    if (event.type === 'error' && event.reason === 'aborted') aborted = true
  }
  expect(controller.signal.aborted).toBe(true)
  expect(succeeded).toBe(false)
  expect(aborted).toBe(true)
  expect((await stream.result()).stopReason).toBe('aborted')
})

describe('streamed tool-call arguments (patched pi-ai)', () => {
  it('openai-completions parses arguments once, at the end of the call', async () => {
    const server = await mockServer([{ events: [
      JSON.stringify({ choices: [{
        delta: {
          role: 'assistant',
          tool_calls: [{ index: 0, id: 'call_1', type: 'function', function: { name: 'write', arguments: '' } }],
        },
        index: 0, finish_reason: null,
      }] }),
      ...fragments.map(fragment => JSON.stringify({
        choices: [{ delta: { tool_calls: [{ index: 0, function: { arguments: fragment } }] }, index: 0, finish_reason: null }],
      })),
      '{"choices":[{"delta":{},"index":0,"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":3,"completion_tokens":1}}',
      '[DONE]',
    ] }])
    const events = streamCompletions(model('openai-completions', server.url), context, { apiKey: 'test-key' })
    const { partials, final } = await collect(events)
    expect(partials).toHaveLength(fragments.length)
    expect(partials.every(partial => JSON.stringify(partial) === '{}')).toBe(true)
    expect(final).toEqual(args)
  })

  it('openai-responses parses arguments once, at the end of the call', async () => {
    const item = { type: 'function_call', call_id: 'call_1', id: 'fc_1', name: 'write' }
    const server = await mockServer([{ events: [
      '{"type":"response.created","response":{"id":"resp_1"}}',
      JSON.stringify({ type: 'response.output_item.added', output_index: 0, item: { ...item, arguments: '' } }),
      ...fragments.map(fragment => JSON.stringify({ type: 'response.function_call_arguments.delta', output_index: 0, delta: fragment })),
      JSON.stringify({ type: 'response.function_call_arguments.done', output_index: 0, arguments: argsJson }),
      JSON.stringify({ type: 'response.output_item.done', output_index: 0, item: { ...item, arguments: argsJson } }),
      JSON.stringify({ type: 'response.completed', response: {
        id: 'resp_1', status: 'completed', output: [], usage: { input_tokens: 3, output_tokens: 1, total_tokens: 4 },
      } }),
    ] }])
    const events = streamResponses(model('openai-responses', server.url), context, { apiKey: 'test-key' })
    const { partials, final } = await collect(events)
    expect(partials).toHaveLength(fragments.length)
    expect(partials.every(partial => JSON.stringify(partial) === '{}')).toBe(true)
    expect(final).toEqual(args)
  })
})
