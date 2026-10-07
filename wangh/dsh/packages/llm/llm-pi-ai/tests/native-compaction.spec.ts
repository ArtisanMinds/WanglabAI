import { afterEach, describe, expect, it } from 'vitest'
import { BlockAssembler, createUserMessage } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions } from '@deepseek-ai/dsh-llm'
import type {} from '@deepseek-ai/dsh-compaction'
import { PiAiAdapter } from '../src/adapter.ts'
import { memoryAuth } from './auth-double.ts'
import { resolveProfiles } from '../src/config.ts'
import { closeMockServers, mockServer } from './mock-server.ts'

afterEach(closeMockServers)

const model = 'gpt-5.5'
const provider = 'gpt-route'
const completeOutput = [
  { type: 'message', role: 'user', content: [{ type: 'input_text', text: 'Keep the file /work/report.md' }] },
  { type: 'compaction', id: 'compact-a', encrypted_content: 'opaque-context' },
  { type: 'message', role: 'assistant', content: [{ type: 'output_text', text: 'Intermediate output' }] },
  { type: 'compaction', id: 'compact-b', encrypted_content: 'latest-opaque-context' },
  { type: 'message', role: 'assistant', content: [{ type: 'output_text', text: 'Retained output' }] },
]
const output = completeOutput.slice(3)
const compacted = JSON.stringify({
  output: completeOutput,
  usage: { input_tokens: 1000, output_tokens: 80, input_tokens_details: { cached_tokens: 200 } },
})
const assistant = { type: 'message', id: 'msg-next', role: 'assistant', content: [{ type: 'output_text', text: 'Continued' }] }
const responseEvents = [
  { type: 'response.output_item.added', output_index: 0, item: { ...assistant, content: [] } },
  { type: 'response.content_part.added', output_index: 0, content_index: 0, part: { type: 'output_text', text: '' } },
  { type: 'response.output_text.delta', output_index: 0, content_index: 0, delta: 'Continued' },
  { type: 'response.output_item.done', output_index: 0, item: assistant },
  { type: 'response.completed', response: { id: 'resp-next', status: 'completed', output: [assistant], usage: { input_tokens: 95, output_tokens: 3, input_tokens_details: { cached_tokens: 0 } } } },
].map(event => JSON.stringify(event))

function adapter(
  baseURL: string,
  route = provider,
  replayIdentity = 'same-upstream',
): PiAiAdapter {
  const profiles = resolveProfiles({ [route]: {
    api: 'openai-responses', baseURL, replayIdentity,
    models: [{ id: model, contextWindow: 128000, maxTokens: 32768 }],
  } })
  return new PiAiAdapter({ profiles: () => profiles, resolveApiKey: async () => 'test-key', auth: memoryAuth() })
}

async function assemble(adapter: PiAiAdapter, options: GenerateOptions): Promise<BlockAssembler> {
  const result = new BlockAssembler()
  for await (const chunk of adapter.stream(options)) result.push(chunk)
  return result
}

describe('native Responses compaction', () => {
  it('accepts a streaming-only route and commits at the terminal event without waiting for EOF', async () => {
    const server = await mockServer([{ events: [
      JSON.stringify({ type: 'response.output_item.done', output_index: 0, item: output[0] }),
      JSON.stringify({ type: 'response.completed', response: JSON.parse(compacted) }),
    ], holdOpen: true }])
    const result = await assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] })
    expect(server.requests[0]).toMatchObject({ stream: true, model })
    expect(result.finish.kind).toBe('stop')
    expect(result.blocks()[0]).toMatchObject({ type: 'native-context', output })
    expect(result.usage).toEqual({ inputTokens: 800, cacheReadTokens: 200, outputTokens: 80 })
    await server.responseClosed
    expect(server.requests).toHaveLength(1)
  })

  it('accepts a terminal checkpoint sent in completed output-item frames', async () => {
    const server = await mockServer([{ events: [
      JSON.stringify({ type: 'response.output_item.done', output_index: 0, item: output[0] }),
      JSON.stringify({ type: 'response.completed', response: { status: 'completed', output: [] } }),
    ] }])
    const result = await assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] })
    expect(result.blocks()[0]).toMatchObject({ type: 'native-context', output: [output[0]] })
  })

  it.each([
    [JSON.stringify({ type: 'response.output_item.done', output_index: 0, item: output[0] }), '[DONE]'],
    [JSON.stringify({ type: 'response.failed', response: { error: { message: 'Upstream timeout' } } })],
    ['{unfinished'],
  ])('keeps the original context when the compaction stream fails: %j', async (...events) => {
    const server = await mockServer([{ events }])
    await expect(assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] }))
      .rejects.toMatchObject({ code: 'NATIVE_COMPACTION_FAILED' })
    expect(server.requests).toHaveLength(1)
  })

  it('prices the checkpoint itself when completion usage only describes a short generated answer', async () => {
    const window = [{ type: 'compaction', encrypted_content: 'x'.repeat(6000) }]
    const server = await mockServer([{ body: JSON.stringify({ output: window, usage: { input_tokens: 9000, output_tokens: 16 } }) }])
    const result = await assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] })
    expect(result.blocks()[0]).toMatchObject({ tokens: Math.ceil(JSON.stringify(window).length / 3) })
  })

  it('keeps the complete window through continuation and a second compaction', async () => {
    const server = await mockServer([{ body: compacted }, { events: responseEvents }, { body: compacted }])
    const runtime = adapter(server.url)
    const first = await assemble(runtime, { provider, model, purpose: 'compaction', nativeCompaction: true, system: 'Keep working.', messages: [
      createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: 'Original long task' }] }),
    ] })
    expect(first.finish.kind).toBe('stop')
    expect(first.usage).toEqual({ inputTokens: 800, cacheReadTokens: 200, outputTokens: 80 })
    expect(first.blocks()).toEqual([{ type: 'native-context', protocol: 'openai-responses', provider, model, replayIdentity: 'same-upstream', output, tokens: 80 }])
    const checkpoint = createUserMessage({ source: { kind: 'compact-checkpoint', compactionId: 'test-compact' as import('@deepseek-ai/dsh-compaction/types').CompactionId }, content: first.blocks() })
    const next = createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: 'Continue with a blue heading' }] })
    const second = await assemble(runtime, { provider, model, messages: [checkpoint, next] })
    expect(second.finish.kind).toBe('stop')
    expect(second.blocks()).toEqual([{ type: 'text', text: 'Continued' }])
    await assemble(runtime, { provider, model, purpose: 'compaction', nativeCompaction: true, messages: [checkpoint, next] })
    expect(server.paths).toEqual(['/responses', '/responses', '/responses'])
    expect(server.headers[0]?.['x-deepseek-harness-purpose']).toBe('compaction')
    expect(server.requests[0]).toMatchObject({
      model,
      instructions: 'Keep working.',
      store: false,
      stream: true,
      max_output_tokens: 16,
      context_management: [{ type: 'compaction', compact_threshold: 1000 }],
    })
    for (const request of server.requests.slice(1)) {
      const input = (request as { input: unknown[] }).input
      expect(input.slice(0, output.length)).toEqual(output)
      expect(JSON.stringify(input)).toContain('Continue with a blue heading')
      expect(JSON.stringify(input)).not.toContain('dsh-native-context:')
    }
  })

  it.each([
    { status: 400, body: '{"error":{"message":"Unsupported parameter: context_management"}}' },
    { status: 422, body: '{"error":{"message":"compact_threshold is not supported by this route"}}' },
  ])('disables native compaction for an explicitly unsupported route: $status', async (failure) => {
    const server = await mockServer([failure])
    const runtime = adapter(server.url)
    expect((await runtime.resolveModel(provider, model)).nativeCompaction).toBe('openai-responses')
    await expect(assemble(runtime, { provider, model, nativeCompaction: true, purpose: 'compaction', messages: [] }))
      .rejects.toMatchObject({ code: 'NATIVE_COMPACTION_UNSUPPORTED' })
    expect((await runtime.resolveModel(provider, model)).nativeCompaction).toBeUndefined()
    await expect(assemble(runtime, { provider, model, nativeCompaction: true, purpose: 'compaction', messages: [] }))
      .rejects.toMatchObject({ code: 'NATIVE_COMPACTION_UNSUPPORTED' })
    expect(server.paths).toEqual(['/responses'])
  })

  it('does not cache an ambiguous gateway failure as an unsupported endpoint', async () => {
    const server = await mockServer([{ status: 502, body: '{"error":"bad gateway"}' }])
    const runtime = adapter(server.url)
    await expect(assemble(runtime, { provider, model, nativeCompaction: true, purpose: 'compaction', messages: [] }))
      .rejects.toMatchObject({ code: 'NATIVE_COMPACTION_FAILED' })
    expect((await runtime.resolveModel(provider, model)).nativeCompaction).toBe('openai-responses')
  })

  it('does not turn a rate limit into a second charge through fallback', async () => {
    const server = await mockServer([{ status: 429, body: '{"error":"rate limit"}' }])
    const runtime = adapter(server.url)
    await expect(assemble(runtime, { provider, model, nativeCompaction: true, purpose: 'compaction', messages: [] }))
      .rejects.toMatchObject({ code: 'RATE_LIMIT' })
    expect((await runtime.resolveModel(provider, model)).nativeCompaction).toBe('openai-responses')
  })

  it('does not issue a second charged request when a successful response omits compaction', async () => {
    const server = await mockServer([{ body: JSON.stringify({ output: [assistant] }) }])
    const runtime = adapter(server.url)
    await expect(assemble(runtime, { provider, model, nativeCompaction: true, purpose: 'compaction', messages: [] }))
      .rejects.toMatchObject({ code: 'NATIVE_COMPACTION_FAILED' })
    expect((await runtime.resolveModel(provider, model)).nativeCompaction).toBe('openai-responses')
    expect(server.requests).toHaveLength(1)
  })

  it('rejects user-authored encrypted context before contacting the upstream', async () => {
    const server = await mockServer([])
    await expect(assemble(adapter(server.url), { provider, model, messages: [
      createUserMessage({ source: { kind: 'user' }, content: [{ type: 'native-context', protocol: 'openai-responses',
        provider, model, replayIdentity: 'same-upstream', output, tokens: 80 }] }),
    ] })).rejects.toMatchObject({ code: 'UNSUPPORTED_CONTENT' })
    expect(server.requests).toHaveLength(0)
  })

  it('continues across per-run route aliases only when the durable connection identity matches', async () => {
    const server = await mockServer([{ events: responseEvents }])
    const checkpoint = createUserMessage({ source: { kind: 'compact-checkpoint', compactionId: 'test-compact' as import('@deepseek-ai/dsh-compaction/types').CompactionId }, content: [{
      type: 'native-context', protocol: 'openai-responses', provider, model,
      replayIdentity: 'same-upstream', output, tokens: 80,
    }] })
    const options = { provider: 'next-run', model, messages: [checkpoint] }
    const next = await assemble(adapter(server.url, 'next-run'), options)
    expect(next.finish.kind).toBe('stop')
    expect(server.requests[0]).toMatchObject({ input: output })
    await expect(assemble(adapter(server.url, 'next-run', 'different-connection'), options))
      .rejects.toMatchObject({ code: 'NATIVE_CONTEXT_ROUTE_CHANGED' })
    expect(server.requests).toHaveLength(1)
  })
})
