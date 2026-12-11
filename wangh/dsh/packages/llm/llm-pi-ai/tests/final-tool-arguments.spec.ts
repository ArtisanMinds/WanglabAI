import { afterEach, describe, expect, it, onTestFinished } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import LlmRuntime from '@deepseek-ai/dsh-llm'
import type { StreamChunk } from '@deepseek-ai/dsh-llm'
import { validateToolArguments } from '@earendil-works/pi-ai'
import { parseToolCallArguments } from '@earendil-works/pi-ai/utils/json-parse'
import { PiAiAdapter } from '../src/adapter.ts'
import { resolveProfiles } from '../src/config.ts'
import { memoryAuth } from './auth-double.ts'
import { assemble } from './assemble.ts'
import { closeMockServers, mockServer } from './mock-server.ts'

afterEach(closeMockServers)

const provider = 'test-gateway'
const model = 'test-model'

async function harness(api: 'openai-completions' | 'openai-responses', baseURL: string): Promise<Context> {
  const profiles = resolveProfiles({ [provider]: {
    api, baseURL, models: [{ id: model, contextWindow: 8192, maxTokens: 100 }],
  } })
  const ctx = new Context()
  onTestFinished(async () => { await ctx.fiber.dispose() })
  await ctx.plugin(LlmRuntime)
  ctx.llm.registerAdapter([provider], new PiAiAdapter({
    profiles: () => profiles, resolveApiKey: async () => 'test-key', auth: memoryAuth(),
  }))
  return ctx
}

function completion(delta: Record<string, unknown>, finish: string | null = null): string {
  return JSON.stringify({ choices: [{ delta, index: 0, finish_reason: finish }] })
}

async function collect(chunks: AsyncIterable<StreamChunk>): Promise<StreamChunk[]> {
  const result: StreamChunk[] = []
  for await (const chunk of chunks) result.push(chunk)
  return result
}

describe('final tool-call argument validation', () => {
  // earendil-works/pi#10897: a valid prefix must never become executable arguments.
  it.each(['{"key":"prefix", broken}', '{"key":', 'null', '[]', '42', '"text"'])('rejects complete malformed arguments: %s', (raw) => {
    const parsed = parseToolCallArguments(raw)
    expect(parsed.arguments).toEqual({})
    expect(parsed.argumentsError).toContain(`Received arguments:\n${raw}`)
    const tool = { name: 'noop', description: '', parameters: { type: 'object' as const, properties: {} } }
    expect(() => { validateToolArguments(tool, { type: 'toolCall', id: 'call', name: 'noop', ...parsed }) })
      .toThrow(`Invalid arguments for tool "noop": ${parsed.argumentsError}`)
  })

  it.each([undefined, '', '  ', '{}'])('accepts empty object arguments: %s', (raw) => {
    expect(parseToolCallArguments(raw)).toEqual({ arguments: {} })
  })

  it('retains JSON string repair without accepting an incomplete object', () => {
    expect(parseToolCallArguments(String.raw`{"text":"\usepackage{amsmath}","next":42}`))
      .toEqual({ arguments: { text: '\\usepackage{amsmath}', next: 42 } })
    expect(parseToolCallArguments('{"text":"unterminated').argumentsError).toContain('Received arguments:')
  })

  it('rejects malformed completions arguments before an executable call is assembled', async () => {
    const raw = '{"key":"prefix", broken}'
    const server = await mockServer([{ events: [
      completion({ tool_calls: [{ index: 0, id: 'call-one', type: 'function', function: { name: 'lookup', arguments: raw } }] }),
      completion({}, 'tool_calls'), '[DONE]',
    ] }])
    const ctx = await harness('openai-completions', server.url)
    const chunks = await collect(ctx.llm.stream({ provider, model, messages: [] }))
    expect(chunks.at(-1)).toMatchObject({ type: 'finish', reason: { kind: 'error', failure: { code: 'INVALID_TOOL_ARGUMENTS', message: expect.stringContaining(raw) } } })
    expect(chunks.filter(chunk => chunk.type === 'block-end' && chunk.block.type === 'tool-call')).toEqual([])
  })

  it.each(['{"key":"prefix"}', ''])('rejects malformed Responses final arguments even when the streamed prefix was %s', async (prefix) => {
    const raw = '{"key":"final", broken}'
    const tool = { type: 'function_call', id: 'fc-one', call_id: 'call-one', name: 'lookup' }
    const server = await mockServer([{ events: [
      { type: 'response.output_item.added', output_index: 0, item: { ...tool, arguments: '' } },
      { type: 'response.function_call_arguments.delta', output_index: 0, delta: prefix },
      { type: 'response.output_item.done', output_index: 0, item: { ...tool, arguments: raw } },
      { type: 'response.completed', response: { id: 'resp-tool', status: 'completed', output: [] } },
    ].map(event => JSON.stringify(event)) }])
    const ctx = await harness('openai-responses', server.url)
    const chunks = await collect(ctx.llm.stream({ provider, model, messages: [] }))
    expect(chunks.at(-1)).toMatchObject({ type: 'finish', reason: { kind: 'error', failure: { code: 'INVALID_TOOL_ARGUMENTS', message: expect.stringContaining(raw) } } })
    expect(chunks.filter(chunk => chunk.type === 'block-end' && chunk.block.type === 'tool-call')).toEqual([])
  })

  // earendil-works/pi#10926: proxies can combine reasoning and answer in one delta.
  it.each(['reasoning_content', 'reasoning', 'reasoning_text', 'reasoning_details'])('places %s before content and tools from the same chunk', async (field) => {
    const reasoning = field === 'reasoning_details'
      ? [{ type: 'reasoning.text', text: 'Think', id: 'reasoning-one', format: 'unknown', index: 0 }]
      : 'Think'
    const server = await mockServer([{ events: [
      completion({ [field]: reasoning, content: 'Answer', tool_calls: [{
        index: 0, id: 'call-one', type: 'function', function: { name: 'lookup', arguments: '{}' },
      }] }),
      completion({}, 'tool_calls'), '[DONE]',
    ] }])
    const result = await assemble(await harness('openai-completions', server.url), { provider, model, messages: [] })
    expect(result.message.content.map(block => block.type)).toEqual(['reasoning', 'text', 'tool-call'])
    expect(result.message.content[1]).toEqual({ type: 'text', text: 'Answer' })
    if (field !== 'reasoning_details') expect(result.message.content[0]).toEqual({ type: 'reasoning', text: 'Think' })
    expect(result.finish).toEqual({ kind: 'tool-calls' })
  })
})
