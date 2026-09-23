/** Installed model metadata must survive tenant routes and reach the native serializer. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import LlmRuntime, { createUserMessage, ReasoningEffortId } from '@deepseek-ai/dsh-llm'
import * as LlmPiAi from '@deepseek-ai/dsh-llm-pi-ai'
import { getBuiltinModels } from '@earendil-works/pi-ai/providers/all'
import type { BuiltinProvider } from '@earendil-works/pi-ai/providers/all'
import type { ModelThinkingLevel } from '@earendil-works/pi-ai'
import { THINKING_LEVELS } from '../src/catalog.ts'
import { assemble } from './assemble.ts'
import { closeMockServers, mockServer, textEvents } from './mock-server.ts'

const ROUTE = 'wanglab-model-catalog-test'
const KEY_ENV = 'PI_CATALOG_TEST_KEY'
const GROK_47_EFFORTS = { low: 'low', medium: 'medium', high: 'high', xhigh: 'xhigh' } as const
const contexts: Context[] = []

beforeEach(() => {
  vi.stubEnv(KEY_ENV, 'test-key')
})

afterEach(async () => {
  await Promise.all(contexts.splice(0).map(ctx => ctx.fiber.dispose()))
  await closeMockServers()
  vi.unstubAllEnvs()
})

async function mount(profile: LlmPiAi.PiAiProviderProfile): Promise<Context> {
  const ctx = new Context()
  contexts.push(ctx)
  await ctx.plugin(LlmRuntime)
  await ctx.plugin(LlmPiAi, { providers: { [ROUTE]: { apiKeyEnv: KEY_ENV, ...profile } } })
  return ctx
}

interface ModelCase {
  provider: BuiltinProvider
  model: string
  levels: readonly ModelThinkingLevel[]
  selected: ModelThinkingLevel
  wire: Record<string, unknown>
}

const cases: ModelCase[] = [
  {
    provider: 'openai', model: 'gpt-6-astra',
    levels: ['low', 'medium', 'high', 'xhigh', 'max'], selected: 'max',
    wire: { reasoning: { effort: 'max' } },
  },
  ...['gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-5.6-luna'].map((model): ModelCase => ({
    provider: 'openai', model,
    levels: ['off', 'low', 'medium', 'high', 'xhigh', 'max'], selected: 'max',
    wire: { reasoning: { effort: 'max' } },
  })),
  {
    provider: 'openai', model: 'gpt-5.5',
    levels: ['off', 'low', 'medium', 'high', 'xhigh'], selected: 'off',
    wire: { reasoning: { effort: 'none' } },
  },
  ...['claude-opus-4-6', 'claude-sonnet-4-6'].map((model): ModelCase => ({
    provider: 'anthropic', model,
    levels: ['off', 'minimal', 'low', 'medium', 'high', 'max'], selected: 'max',
    wire: { thinking: { type: 'adaptive' }, output_config: { effort: 'max' } },
  })),
  ...['claude-opus-4-8', 'claude-sonnet-5'].map((model): ModelCase => ({
    provider: 'anthropic', model,
    levels: ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'], selected: 'xhigh',
    wire: { thinking: { type: 'adaptive' }, output_config: { effort: 'xhigh' } },
  })),
  {
    provider: 'anthropic', model: 'claude-fable-5',
    levels: ['minimal', 'low', 'medium', 'high', 'xhigh', 'max'], selected: 'max',
    wire: { thinking: { type: 'adaptive' }, output_config: { effort: 'max' } },
  },
  ...['claude-opus-5', 'claude-fable-5-1'].map((model): ModelCase => ({
    provider: 'anthropic', model,
    levels: ['minimal', 'low', 'medium', 'high', 'xhigh', 'max'], selected: 'max',
    wire: {
      thinking: { type: 'adaptive', block_binding: { prefix_mismatch_behavior: 'drop_block' } },
      output_config: { effort: 'high' },
      messages: expect.arrayContaining([{ role: 'system', content: [], output_config: { effort: 'max' } }]),
    },
  })),
  {
    provider: 'google', model: 'gemini-3.1-pro-preview',
    levels: ['low', 'high'], selected: 'low',
    wire: { generationConfig: { thinkingConfig: { thinkingLevel: 'LOW' } } },
  },
  {
    provider: 'google', model: 'gemini-3.8-flash',
    levels: ['minimal', 'low', 'medium', 'high'], selected: 'medium',
    wire: { generationConfig: { thinkingConfig: { thinkingLevel: 'MEDIUM' } } },
  },
  {
    provider: 'zai', model: 'glm-5.3',
    levels: ['low', 'high', 'max'], selected: 'max',
    wire: { thinking: { type: 'enabled', clear_thinking: false }, reasoning_effort: 'max' },
  },
  {
    provider: 'moonshotai', model: 'kimi-k3',
    levels: ['low', 'high', 'max'], selected: 'low',
    wire: { reasoning_effort: 'low' },
  },
  ...['deepseek-v4-flash', 'deepseek-v4-flash-vision-exp'].map((model): ModelCase => ({
    provider: 'deepseek', model,
    levels: ['off', 'low', 'high', 'max'], selected: 'low',
    wire: { thinking: { type: 'enabled' }, reasoning_effort: 'low' },
  })),
  {
    provider: 'deepseek', model: 'deepseek-v4-pro',
    levels: ['off', 'high', 'max'], selected: 'high',
    wire: { thinking: { type: 'enabled' }, reasoning_effort: 'high' },
  },
  {
    provider: 'xai', model: 'grok-4.5',
    levels: ['low', 'medium', 'high'], selected: 'high',
    wire: { reasoning: { effort: 'high' } },
  },
  {
    provider: 'xai', model: 'grok-4.6',
    levels: ['low', 'medium', 'high', 'xhigh'], selected: 'xhigh',
    wire: { reasoning: { effort: 'xhigh' } },
  },
]

describe('native catalog reasoning on tenant routes', () => {
  it('routes GPT-6 Sol through Responses with all documented efforts and function tools', async () => {
    const efforts = ['off', 'low', 'medium', 'high', 'xhigh', 'max'] as const
    const server = await mockServer(efforts.map(() => ({
      status: 401, body: JSON.stringify({ error: { message: 'captured' } }),
    })))
    const ctx = await mount({
      catalogProvider: 'openai', baseURL: `${server.url}/v1`,
      models: [{ id: 'sol-alias', catalogModelId: 'gpt-6-sol', requestModelId: 'gpt-6-sol' }],
    })
    const info = await ctx.llm.resolveModelInfo(ROUTE, 'sol-alias')
    expect(info.reasoning?.efforts.map(item => item.id)).toEqual(efforts)
    expect(info.context?.contextWindow).toBe(1_050_000)
    for (const effort of efforts) {
      await assemble(ctx, {
        provider: ROUTE, model: 'sol-alias', reasoningEffort: ReasoningEffortId(effort),
        messages: [createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: 'Call lookup.' }] })],
        tools: [{ name: 'lookup', description: 'Look up a value', parameters: { type: 'object', properties: {} } }],
      })
      expect(server.requests.at(-1)).toMatchObject({
        model: 'gpt-6-sol', reasoning: { effort: effort === 'off' ? 'none' : effort },
        tools: [{ type: 'function', name: 'lookup' }],
      })
      expect(server.paths.at(-1)).toBe('/v1/responses')
    }
  })

  it('uses declared Grok 4.7 efforts and function tools before the installed catalog includes it', async () => {
    const efforts = ['low', 'medium', 'high', 'xhigh'] as const
    const server = await mockServer(Array.from({ length: efforts.length + 1 }, () => ({
      status: 401, body: JSON.stringify({ error: { message: 'captured' } }),
    })))
    const ctx = await mount({
      catalogProvider: 'xai', api: 'openai-responses', baseURL: `${server.url}/v1`, reasoning: 'high',
      models: [{
        id: 'grok-4.7', contextWindow: 256000, compactionThresholdTokens: 220000,
        input: ['text', 'image'], compat: { supportsLongCacheRetention: false },
        reasoningEfforts: GROK_47_EFFORTS,
      }],
    })
    const info = await ctx.llm.resolveModelInfo(ROUTE, 'grok-4.7')
    expect(info.reasoning?.efforts.map(item => item.id)).toEqual(efforts)
    expect(info.reasoning?.defaultEffort).toBe('high')
    expect(info.context?.contextWindow).toBe(256000)
    for (const effort of [undefined, ...efforts]) {
      await assemble(ctx, {
        provider: ROUTE, model: 'grok-4.7',
        ...effort === undefined ? {} : { reasoningEffort: ReasoningEffortId(effort) },
        messages: [createUserMessage({ content: [{ type: 'text', text: 'Call lookup.' }], source: { kind: 'user' } })],
        tools: [{ name: 'lookup', description: 'Look up a value', parameters: { type: 'object', properties: {} } }],
      })
      expect(server.requests.at(-1)).toMatchObject({
        model: 'grok-4.7', reasoning: { effort: effort ?? 'high' },
        tools: [{ type: 'function', name: 'lookup' }],
      })
      expect(server.paths.at(-1)).toBe('/v1/responses')
    }
    for (const effort of ['off', 'minimal', 'max']) {
      const rejected = await assemble(ctx, {
        provider: ROUTE, model: 'grok-4.7', messages: [], reasoningEffort: ReasoningEffortId(effort),
      })
      expect(rejected.finish).toMatchObject({ kind: 'error', failure: { code: 'UNSUPPORTED_REASONING_EFFORT' } })
    }
    expect(server.requests).toHaveLength(5)
  })

  it('replays Grok 4.7 encrypted reasoning even when the response has no visible reasoning text', async () => {
    const reasoning = { type: 'reasoning', id: 'rs-47', summary: [], encrypted_content: 'opaque-grok-reasoning' }
    const message = { type: 'message', id: 'msg-47', role: 'assistant', content: [{ type: 'output_text', text: 'OK' }] }
    const events = [
      { type: 'response.output_item.added', output_index: 0, item: { type: 'reasoning', id: reasoning.id, summary: [] } },
      { type: 'response.output_item.done', output_index: 0, item: reasoning },
      { type: 'response.output_item.added', output_index: 1, item: { ...message, content: [] } },
      { type: 'response.content_part.added', output_index: 1, content_index: 0, part: { type: 'output_text', text: '' } },
      { type: 'response.output_text.delta', output_index: 1, content_index: 0, delta: 'OK' },
      { type: 'response.output_item.done', output_index: 1, item: message },
      { type: 'response.completed', response: { id: 'resp-47', status: 'completed', output: [reasoning, message], usage: { input_tokens: 12, output_tokens: 3 } } },
    ].map(event => JSON.stringify(event))
    const server = await mockServer([
      { events }, { status: 401, body: JSON.stringify({ error: { message: 'captured' } }) },
    ])
    const ctx = await mount({
      catalogProvider: 'xai', api: 'openai-responses', baseURL: `${server.url}/v1`, reasoning: 'high',
      models: [{ id: 'grok-4.7', reasoningEfforts: GROK_47_EFFORTS }],
    })
    const prompt = createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: 'Say OK.' }] })
    const first = await assemble(ctx, { provider: ROUTE, model: 'grok-4.7', messages: [prompt] })
    expect(first.finish.kind).toBe('stop')
    await assemble(ctx, {
      provider: ROUTE, model: 'grok-4.7', messages: [prompt, first.message,
        createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: 'Continue.' }] }),
      ],
    })
    expect(server.requests[1]).toMatchObject({ input: expect.arrayContaining([reasoning]) })
  })

  it.each(['low', 'high'] as const)('maps the New API Gemini 3.1 Pro id to native %s without Minimal', async (effort) => {
    const server = await mockServer([{ status: 401, body: JSON.stringify({ error: { message: 'captured' } }) }])
    const ctx = await mount({
      catalogProvider: 'google', api: 'google-generative-ai', baseURL: `${server.url}/v1beta`,
      models: [{ id: 'gemini-3.1-pro' }],
    })
    const info = await ctx.llm.resolveModelInfo(ROUTE, 'gemini-3.1-pro')
    expect(info.reasoning?.efforts.map(item => item.id)).toEqual(['low', 'high'])
    await assemble(ctx, {
      provider: ROUTE, model: 'gemini-3.1-pro', reasoningEffort: ReasoningEffortId(effort),
      messages: [createUserMessage({ content: [{ type: 'text', text: 'Hello' }], source: { kind: 'user' } })],
    })
    expect(server.paths).toEqual(['/v1beta/models/gemini-3.1-pro:streamGenerateContent?alt=sse'])
    expect(server.requests[0]).toMatchObject({ generationConfig: { thinkingConfig: { thinkingLevel: effort.toUpperCase() } } })
    const rejected = await assemble(ctx, {
      provider: ROUTE, model: 'gemini-3.1-pro', messages: [], reasoningEffort: ReasoningEffortId('minimal'),
    })
    expect(rejected.finish).toMatchObject({ kind: 'error', failure: { code: 'UNSUPPORTED_REASONING_EFFORT' } })
    expect(server.requests).toHaveLength(1)
  })

  it.each(['low', 'high'] as const)('keeps the native Gemini Pro serializer behind a display alias at %s', async (effort) => {
    const server = await mockServer([{ status: 401, body: JSON.stringify({ error: { message: 'captured' } }) }])
    const ctx = await mount({
      catalogProvider: 'google', api: 'google-generative-ai', baseURL: `${server.url}/v1beta`,
      models: [{ id: 'Gemini 3.1 pro', catalogModelId: 'gemini-3.1-pro-preview', requestModelId: 'gemini-3.1-pro-preview' }],
    })
    const result = await assemble(ctx, {
      provider: ROUTE, model: 'Gemini 3.1 pro',
      messages: [createUserMessage({ content: [{ type: 'text', text: 'Hello' }], source: { kind: 'user' } })],
      reasoningEffort: ReasoningEffortId(effort),
    })
    expect(server.paths, JSON.stringify(result.finish)).toEqual(['/v1beta/models/gemini-3.1-pro-preview:streamGenerateContent?alt=sse'])
    expect(server.requests[0]).toMatchObject({ generationConfig: { thinkingConfig: { thinkingLevel: effort.toUpperCase() } } })
    expect(server.requests[0]).not.toHaveProperty('generationConfig.thinkingConfig.thinkingBudget')
  })

  it('applies a channel effort map to selection, default requests, and metadata calls', async () => {
    const server = await mockServer(Array.from({ length: 2 }, () => ({ status: 401, body: JSON.stringify({ error: { message: 'captured' } }) })))
    const ctx = await mount({
      catalogProvider: 'google', api: 'google-generative-ai', baseURL: `${server.url}/v1beta`,
      models: [{ id: 'gemini-3.8-flash', reasoningEfforts: { low: 'LOW', medium: 'MEDIUM', high: 'HIGH' } }],
    })
    const info = await ctx.llm.resolveModelInfo(ROUTE, 'gemini-3.8-flash')
    expect(info.reasoning?.efforts.map(effort => effort.id)).toEqual(['low', 'medium', 'high'])
    expect(info.reasoning?.defaultEffort).toBe('low')
    for (const purpose of [undefined, 'session-title'] as const) {
      await assemble(ctx, {
        provider: ROUTE, model: 'gemini-3.8-flash',
        messages: [createUserMessage({ content: [{ type: 'text', text: 'Hello' }], source: { kind: 'user' } })],
        ...purpose === undefined ? {} : { purpose },
      })
    }
    for (const request of server.requests) {
      expect(request).toMatchObject({ generationConfig: { thinkingConfig: { thinkingLevel: 'LOW' } } })
    }
    const rejected = await assemble(ctx, {
      provider: ROUTE, model: 'gemini-3.8-flash', messages: [], reasoningEffort: ReasoningEffortId('minimal'),
    })
    expect(rejected.finish).toMatchObject({ kind: 'error', failure: { code: 'UNSUPPORTED_REASONING_EFFORT' } })
    expect(server.requests).toHaveLength(2)
  })

  it('dispatches the renamed DeepSeek Flash id with the native Flash thinking format', async () => {
    const server = await mockServer([{ events: textEvents }])
    const ctx = await mount({
      catalogProvider: 'deepseek', api: 'openai-completions', baseURL: server.url,
      models: [{ id: 'deepseek-flash' }],
    })
    const result = await assemble(ctx, {
      provider: ROUTE, model: 'deepseek-flash', reasoningEffort: ReasoningEffortId('low'),
      messages: [createUserMessage({ content: [{ type: 'text', text: 'hello' }], source: { kind: 'user' } })],
    })
    expect(result.finish.kind).toBe('stop')
    expect(server.requests[0]).toMatchObject({
      model: 'deepseek-flash', thinking: { type: 'enabled' }, reasoning_effort: 'low',
    })
  })

  it.each(cases)('$provider/$model preserves its supported efforts and native request fields', async (entry) => {
    const catalog = getBuiltinModels(entry.provider).find(model => model.id === entry.model)
    if (catalog === undefined) throw new Error(`installed catalog is missing ${entry.provider}/${entry.model}`)
    const server = await mockServer([{
      status: 401,
      body: JSON.stringify({ error: { code: 401, message: 'request captured', status: 'UNAUTHENTICATED' } }),
    }])
    const nativeGemini = catalog.api === 'google-generative-ai'
    const ctx = await mount({
      catalogProvider: entry.provider,
      api: catalog.api,
      baseURL: catalog.api === 'anthropic-messages'
        ? server.url : `${server.url}/${nativeGemini ? 'v1beta' : 'v1'}`,
      models: [{ id: entry.model }],
    })

    const info = await ctx.llm.resolveModelInfo(ROUTE, entry.model)
    expect(info.reasoning?.efforts.map(effort => effort.id)).toEqual(entry.levels)
    expect(info.reasoning?.defaultEffort).toBe(entry.levels.find(level => level !== 'off'))
    expect(info.context?.contextWindow).toBe(catalog.contextWindow)

    await assemble(ctx, {
      provider: ROUTE, model: entry.model, maxTokens: 128,
      messages: [createUserMessage({
        content: [{ type: 'text', text: 'Hello' }], source: { kind: 'plugin', plugin: 'test' },
      })],
      reasoningEffort: ReasoningEffortId(entry.selected),
    })

    expect(server.requests).toHaveLength(1)
    expect(server.requests[0]).toMatchObject(entry.wire)
    if (nativeGemini) {
      expect(server.paths).toEqual([`/v1beta/models/${entry.model}:streamGenerateContent?alt=sse`])
      expect(server.requests[0]).not.toHaveProperty('messages')
      expect(server.requests[0]).not.toHaveProperty('reasoning_effort')
    } else {
      const paths = {
        'openai-completions': '/v1/chat/completions',
        'openai-responses': '/v1/responses',
        'anthropic-messages': '/v1/messages?beta=true',
      }
      expect(server.paths).toEqual([paths[catalog.api as keyof typeof paths]])
      expect(server.requests[0]).toMatchObject({ model: entry.model })
    }

    for (const effort of [...THINKING_LEVELS.filter(level => !entry.levels.includes(level)), 'default']) {
      const rejected = await assemble(ctx, {
        provider: ROUTE, model: entry.model, messages: [], reasoningEffort: ReasoningEffortId(effort),
      })
      expect(rejected.finish, `${entry.model} must reject ${effort}`).toMatchObject({
        kind: 'error', failure: { code: 'UNSUPPORTED_REASONING_EFFORT' },
      })
    }
    expect(server.requests).toHaveLength(1)
  })

  it('keeps an upstream model ID while an explicit catalog mapping supplies Astra semantics', async () => {
    const server = await mockServer([{ status: 401, body: JSON.stringify({ error: { message: 'request captured' } }) }])
    const model = 'private-astra-model-id'
    const ctx = await mount({
      catalogProvider: 'openai', api: 'openai-responses', baseURL: `${server.url}/v1`,
      models: [{ id: model, name: 'Private Astra', catalogModelId: 'gpt-6-astra' }],
    })

    const info = await ctx.llm.resolveModelInfo(ROUTE, model)
    expect(info).toMatchObject({ id: model, name: 'Private Astra' })
    expect(info.reasoning?.efforts.map(effort => effort.id)).toEqual(['low', 'medium', 'high', 'xhigh', 'max'])
    await assemble(ctx, { provider: ROUTE, model, messages: [], reasoningEffort: ReasoningEffortId('max') })
    expect(server.requests).toHaveLength(1)
    expect(server.requests[0]).toMatchObject({ model, reasoning: { effort: 'max' } })
  })

  it('does not advertise reasoning for GPT-4o mini or send a requested unsupported level', async () => {
    const server = await mockServer([{ status: 401, body: JSON.stringify({ error: { message: 'request captured' } }) }])
    const ctx = await mount({
      catalogProvider: 'openai', api: 'openai-responses', baseURL: `${server.url}/v1`,
      models: [{ id: 'gpt-4o-mini' }],
    })
    expect((await ctx.llm.resolveModelInfo(ROUTE, 'gpt-4o-mini')).reasoning).toBeUndefined()
    await assemble(ctx, { provider: ROUTE, model: 'gpt-4o-mini', messages: [] })
    expect(server.requests[0]).not.toHaveProperty('reasoning')
    const rejected = await assemble(ctx, {
      provider: ROUTE, model: 'gpt-4o-mini', messages: [], reasoningEffort: ReasoningEffortId('low'),
    })
    expect(rejected.finish).toMatchObject({ kind: 'error', failure: { code: 'UNSUPPORTED_REASONING_EFFORT' } })
    expect(server.requests).toHaveLength(1)
  })
})
