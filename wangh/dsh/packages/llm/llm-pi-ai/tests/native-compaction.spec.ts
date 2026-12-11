import { afterEach, describe, expect, it, vi } from 'vitest'
import { BlockAssembler, createToolResultMessage, createUserMessage, ToolCallId } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions } from '@deepseek-ai/dsh-llm'
import type {} from '@deepseek-ai/dsh-compaction'
import { PiAiAdapter } from '../src/adapter.ts'
import { memoryAuth } from './auth-double.ts'
import { resolveProfiles } from '../src/config.ts'
import { closeMockServers, mockServer } from './mock-server.ts'

afterEach(closeMockServers)
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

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
const compactedResponse = {
  output: completeOutput,
  usage: { input_tokens: 1000, output_tokens: 80, input_tokens_details: { cached_tokens: 200 } },
}
const compacted = JSON.stringify(compactedResponse)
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
  streamIdleTimeoutMs = 300000,
): PiAiAdapter {
  const profiles = resolveProfiles({ [route]: {
    api: 'openai-responses', baseURL, replayIdentity, streamIdleTimeoutMs,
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
  it.each(['compaction', 'compaction_summary', 'context_compaction'])(
    'replays the latest encrypted %s item through continuation and another compaction', async (type) => {
      const checkpoint = { type, encrypted_content: 'x'.repeat(120) }
      const window = [{ ...checkpoint, type: type === 'compaction_summary' ? 'compaction' : type }, assistant]
      const server = await mockServer([
        { body: JSON.stringify({ output: [output[0], checkpoint, assistant] }) },
        { events: responseEvents },
        { body: JSON.stringify({ output: [checkpoint] }) },
      ])
      const runtime = adapter(server.url)
      const result = await assemble(runtime, { provider, model, nativeCompaction: true, messages: [] })
      expect(result.blocks()[0]).toMatchObject({ type: 'native-context', output: window })
      const messages = [createUserMessage({ source: { kind: 'compact-checkpoint',
        compactionId: 'compatible-checkpoint' as import('@deepseek-ai/dsh-compaction/types').CompactionId }, content: result.blocks() })]
      await assemble(runtime, { provider, model, messages })
      await assemble(runtime, { provider, model, nativeCompaction: true, messages })
      expect(server.requests[1]).toMatchObject({ input: window })
      expect(server.requests[2]).toMatchObject({ input: [...window, { type: 'compaction_trigger' }] })
    },
  )

  it('retains a streamed checkpoint when terminal output omits its encrypted content', async () => {
    const checkpoint = { type: 'context_compaction', id: 'cmp-streamed', encrypted_content: 'x'.repeat(120) }
    const server = await mockServer([{ events: [
      JSON.stringify({ type: 'response.output_item.done', output_index: 0, item: checkpoint }),
      JSON.stringify({ type: 'response.output_item.done', output_index: 1, item: assistant }),
      JSON.stringify({ type: 'response.completed', response: { status: 'completed', output: [{ type: checkpoint.type, id: checkpoint.id }] } }),
    ] }])
    const result = await assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] })
    expect(result.blocks()[0]).toMatchObject({ output: [checkpoint, assistant] })
    expect(server.requests).toHaveLength(1)
  })

  it('accepts a streaming-only route and commits at the terminal event without waiting for EOF', async () => {
    const server = await mockServer([{ events: [
      JSON.stringify({ type: 'response.output_item.done', output_index: 0, item: output[0] }),
      JSON.stringify({ type: 'response.completed', response: compactedResponse }),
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

  it.each([
    { name: 'HTTP bad request', status: 400, body: JSON.stringify({ error: { code: 'context_length_exceeded' } }) },
    { name: 'Responses stream error', events: [JSON.stringify({ type: 'error', code: 'context_length_exceeded' })] },
    { name: 'failed Responses stream', events: [JSON.stringify({ type: 'response.failed', response: {
      error: { message: 'The input exceeds this model context window' },
    } })] },
    { name: 'incomplete Responses stream', events: [JSON.stringify({ type: 'response.incomplete', response: {
      incomplete_details: { reason: 'context_length_exceeded' }, output: [],
    } })] },
  ])('reports provider context overflow in $name without disabling native compaction', async ({ name: _name, ...failure }) => {
    const server = await mockServer([failure])
    const runtime = adapter(server.url)
    await expect(assemble(runtime, { provider, model, nativeCompaction: true, purpose: 'compaction', messages: [] }))
      .rejects.toMatchObject({ code: 'CONTEXT_WINDOW_EXCEEDED' })
    expect((await runtime.resolveModel(provider, model)).nativeCompaction).toBe('openai-responses')
    expect(server.requests).toHaveLength(1)
  })

  it('keeps validation errors distinct when the rejected parameter contains context-overflow wording', async () => {
    const server = await mockServer([{ status: 400, body: JSON.stringify({ error: {
      code: 'invalid_value', message: 'Unsupported input value', param: 'context_length_exceeded',
    } }) }])
    await expect(assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] }))
      .rejects.toMatchObject({ code: 'NATIVE_COMPACTION_FAILED' })
  })

  it.each([1, 12, 13, 6000, 1200000])('normalizes a %i-byte checkpoint while preserving billing and replay', async (bytes) => {
    const window = [{ type: 'compaction', encrypted_content: 'x'.repeat(bytes) }]
    const server = await mockServer([
      { body: JSON.stringify({ output: window, usage: { input_tokens: 9000, output_tokens: 16 } }) },
      { events: responseEvents },
    ])
    const runtime = adapter(server.url)
    const result = await assemble(runtime, { provider, model, nativeCompaction: true, messages: [] })
    expect(result.blocks()[0]).toMatchObject({ tokens: Math.ceil(bytes / 12), output: window })
    expect(result.usage).toEqual({ inputTokens: 9000, outputTokens: 16, cacheReadTokens: 0 })
    const checkpoint = createUserMessage({ source: { kind: 'compact-checkpoint', compactionId: 'sized-compact' as import('@deepseek-ai/dsh-compaction/types').CompactionId }, content: result.blocks() })
    await assemble(runtime, { provider, model, messages: [checkpoint] })
    expect(server.requests[1]).toMatchObject({ input: window })
  })

  it('prices retained Unicode text and complete tool content without transport metadata or JSON escaping', async () => {
    const window = [
      { type: 'compaction', encrypted_content: 'x'.repeat(6000), id: 'metadata'.repeat(3000) },
      { type: 'message', role: 'assistant', content: [{ type: 'output_text', text: '中文🙂\n"\\' }], status: 'completed' },
      { type: 'function_call', name: 'inspect', call_id: 'call-retained', arguments: '{"file":"文档.md"}' },
      { type: 'function_call_output', call_id: 'call-retained', output: [{ type: 'input_text', text: '结果\n"' }] },
    ]
    const server = await mockServer([{ body: JSON.stringify({ output: window, usage: { input_tokens: 9000, output_tokens: 16000 } }) }])
    const result = await assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] })
    expect(result.blocks()[0]).toMatchObject({ tokens: 500 + 4 + 9 + 6, output: window })
    expect(result.usage?.outputTokens).toBe(16000)
  })

  it.each([
    { retained: [{ type: 'reasoning', encrypted_content: 'x'.repeat(1000), summary: [{ type: 'summary_text', text: 'ignored'.repeat(1000) }] }], tokens: 25 },
    { retained: [{ type: 'reasoning', encrypted_content: 'x'.repeat(800) }, { type: 'reasoning', summary: [{ text: 'not replayed'.repeat(1000) }] }], tokens: 0 },
    { retained: [{ type: 'agent_message', author: 'a', recipient: 'b', content: [{ type: 'encrypted_content', encrypted_content: 'x'.repeat(64) }] }], tokens: 10 },
    { retained: [{ type: 'web_search_call', id: 'metadata'.repeat(1000), action: { query: '文档' } }], tokens: 5 },
    { retained: [{ type: 'future_item', payload: 'retain me' }], tokens: 11 },
  ])('accounts for retained $retained.0.type independently of completion usage', async ({ retained, tokens }) => {
    const window = [{ type: 'compaction', encrypted_content: 'x'.repeat(120) }, ...retained]
    const server = await mockServer([{ body: JSON.stringify({ output: window }) }])
    const result = await assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] })
    expect(result.blocks()[0]).toMatchObject({ tokens: 10 + tokens, output: window })
  })

  it('keeps the complete window through continuation and a second compaction', async () => {
    const server = await mockServer([{ body: compacted }, { events: responseEvents }, { body: compacted }])
    const runtime = adapter(server.url)
    const first = await assemble(runtime, { provider, model, purpose: 'compaction', nativeCompaction: true, system: 'Keep working.', messages: [
      createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: 'Original long task' }] }),
    ] })
    expect(first.finish.kind).toBe('stop')
    expect(first.usage).toEqual({ inputTokens: 800, cacheReadTokens: 200, outputTokens: 80 })
    expect(first.blocks()).toEqual([{ type: 'native-context', protocol: 'openai-responses', provider, model, replayIdentity: 'same-upstream', output, tokens: 6 }])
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
      tool_choice: 'none',
    })
    expect(server.requests[0]).not.toHaveProperty('max_output_tokens')
    expect(server.requests[0]).not.toHaveProperty('context_management')
    expect((server.requests[0] as { input: unknown[] }).input.at(-1)).toEqual({ type: 'compaction_trigger' })
    for (const request of server.requests.slice(1)) {
      const input = (request as { input: unknown[] }).input
      expect(input.slice(0, output.length)).toEqual(output)
      expect(JSON.stringify(input)).toContain('Continue with a blue heading')
      expect(JSON.stringify(input)).not.toContain('dsh-native-context:')
    }
  })

  it.each(['function_call', 'custom_tool_call'])('rejects a completed checkpoint with an unanswered %s', async (type) => {
    const window = [output[0], { type, call_id: 'call-native-unanswered', name: 'inspect', arguments: '{}' }]
    const server = await mockServer([{ body: JSON.stringify({ output: window }) }])
    await expect(assemble(adapter(server.url), { provider, model, nativeCompaction: true, messages: [] }))
      .rejects.toMatchObject({ code: 'NATIVE_COMPACTION_FAILED' })
    expect(server.requests).toHaveLength(1)
    expect(server.requests[0]).toMatchObject({ tool_choice: 'none' })
  })

  it.each(['function', 'custom_tool'])('preserves a complete %s call/output pair in the native window', async (type) => {
    const window = [output[0],
      { type: `${type}_call`, call_id: 'call-native-complete', name: 'inspect', arguments: '{}' },
      { type: `${type}_call_output`, call_id: 'call-native-complete', output: 'finished' }]
    const server = await mockServer([{ body: JSON.stringify({ output: window }) }, { events: responseEvents }])
    const runtime = adapter(server.url)
    const first = await assemble(runtime, { provider, model, nativeCompaction: true, messages: [] })
    const checkpoint = createUserMessage({ source: { kind: 'compact-checkpoint', compactionId: 'paired-compact' as import('@deepseek-ai/dsh-compaction/types').CompactionId }, content: first.blocks() })
    expect(first.blocks()[0]).toMatchObject({ output: window })
    await assemble(runtime, { provider, model, messages: [checkpoint] })
    expect(server.requests[1]).toMatchObject({ input: window })
  })

  it('refuses an already saved unanswered call before sending a model request', async () => {
    const server = await mockServer([])
    const checkpoint = createUserMessage({ source: { kind: 'compact-checkpoint', compactionId: 'unanswered-compact' as import('@deepseek-ai/dsh-compaction/types').CompactionId }, content: [{
      type: 'native-context', protocol: 'openai-responses', provider, model, replayIdentity: 'same-upstream',
      output: [output[0]!, { type: 'function_call', call_id: 'call-native-unanswered', name: 'inspect', arguments: '{}' }], tokens: 80,
    }] })
    await expect(assemble(adapter(server.url), { provider, model, messages: [checkpoint] }))
      .rejects.toMatchObject({ code: 'INVALID_NATIVE_CONTEXT' })
    expect(server.requests).toHaveLength(0)
  })

  it('pairs a saved native function call with its following ordinary tool result', async () => {
    const window = [output[0]!, { type: 'function_call', call_id: 'call-native-tail', name: 'inspect', arguments: '{}' }]
    const server = await mockServer([{ events: responseEvents }])
    const checkpoint = createUserMessage({ source: { kind: 'compact-checkpoint', compactionId: 'tail-compact' as import('@deepseek-ai/dsh-compaction/types').CompactionId }, content: [{
      type: 'native-context', protocol: 'openai-responses', provider, model, replayIdentity: 'same-upstream', output: window, tokens: 80,
    }] })
    const result = createToolResultMessage({
      callId: ToolCallId('call-native-tail|fc-native-tail'),
      content: [{ type: 'text', text: 'Finished' }], isError: false,
    })
    await assemble(adapter(server.url), { provider, model, messages: [checkpoint, result] })
    expect(server.requests[0]).toMatchObject({ input: [...window,
      { type: 'function_call_output', call_id: 'call-native-tail', output: 'Finished' }] })
  })

  it.each([
    { status: 400, body: '{"error":{"message":"Invalid input type: compaction_trigger"}}' },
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

/** In-memory provider stream with abort propagation, controlled independently of virtual time. */
function compactionStream(): { write: (frame: string) => void; signal: () => AbortSignal | undefined } {
  let controller: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start(value) { controller = value } })
  let signal: AbortSignal | undefined
  vi.stubGlobal('fetch', vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
    signal = init?.signal ?? undefined
    signal?.addEventListener('abort', () => { controller.error(signal?.reason) }, { once: true })
    return new Response(body, { headers: { 'content-type': 'text/event-stream' } })
  }))
  const encoder = new TextEncoder()
  return { write: (frame) => { controller.enqueue(encoder.encode(frame)) }, signal: () => signal }
}

describe('native compaction idle progress', () => {
  it('completes after several idle intervals while recognized Responses progress continues', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const stream = compactionStream()
    const pending = assemble(adapter('http://fixture.invalid', provider, 'same-upstream', 30), {
      provider, model, nativeCompaction: true, messages: [],
    }).then(value => value, (error: unknown) => error)
    await vi.advanceTimersByTimeAsync(0)
    const events = [
      { type: 'response.created', response: { id: 'resp-compact', status: 'in_progress' } },
      { type: 'response.output_item.added', output_index: 0, item: { type: 'compaction', id: 'compact-progress' } },
      { type: 'response.reasoning_summary_text.delta', output_index: 0, delta: 'progress' },
      { type: 'response.output_item.done', output_index: 0, item: output[0] },
      { type: 'response.completed', response: { output: completeOutput } },
    ]
    for (const event of events) {
      await vi.advanceTimersByTimeAsync(20)
      stream.write(`data: ${JSON.stringify(event)}\n\n`)
      await vi.advanceTimersByTimeAsync(0)
    }
    expect(await pending).toMatchObject({ finish: { kind: 'stop' } })
    expect(vi.getTimerCount()).toBe(0)
  })

  it.each([
    '',
    ': keepalive\n\n',
    'data: {"type":"unrecognized.progress"}\n\n',
    'data: {"type":"response.output_item.added"}\n\n',
    'data: {"type":"response.output_text.delta","output_index":0,"delta":""}\n\n',
  ])('still expires with no valid progress despite transport data %j', async (frame) => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const stream = compactionStream()
    const pending = assemble(adapter('http://fixture.invalid', provider, 'same-upstream', 30), {
      provider, model, nativeCompaction: true, messages: [],
    }).then(value => value, (error: unknown) => error)
    await vi.advanceTimersByTimeAsync(20)
    if (frame.length > 0) stream.write(frame)
    await vi.advanceTimersByTimeAsync(10)
    expect(await pending).toMatchObject({ code: 'TIMEOUT' })
    expect(stream.signal()?.aborted).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('keeps caller cancellation effective after a progress frame', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const stream = compactionStream()
    const controller = new AbortController()
    const pending = assemble(adapter('http://fixture.invalid', provider, 'same-upstream', 30), {
      provider, model, nativeCompaction: true, messages: [], signal: controller.signal,
    }).then(value => value, (error: unknown) => error)
    await vi.advanceTimersByTimeAsync(20)
    stream.write('data: {"type":"response.in_progress","response":{"id":"resp-compact"}}\n\n')
    await vi.advanceTimersByTimeAsync(0)
    controller.abort('cancelled by test')
    expect(await pending).toMatchObject({ code: 'ABORTED' })
    expect(stream.signal()?.aborted).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
  })
})
