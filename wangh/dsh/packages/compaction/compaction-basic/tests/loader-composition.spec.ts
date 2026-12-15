import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { afterEach, describe, expect, it } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import Loader from '@deepseek-ai/cordis-plugin-loader'
import Include from '@deepseek-ai/cordis-plugin-include'
import LlmRuntime, { LlmAdapter, createAssistantMessage, createUserMessage } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions, LlmResolvedModelInfo, StreamChunk } from '@deepseek-ai/dsh-llm'
import { SessionId } from '@deepseek-ai/dsh-session'
import { createUnpublishedSession, MemorySessionDataService } from '@deepseek-ai/dsh-agent-loop-testkit'
import SessionStore from '@deepseek-ai/dsh-session-store'
import PersistedSessionDataService from '@deepseek-ai/dsh-session-data-persisted'
import { agentEvents, installModelSelectionOverride } from '@deepseek-ai/dsh-agent'
import { modelAgent } from './model-agent-fixture.ts'
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection'
import TokenMeter from '@deepseek-ai/dsh-token-meter'
import BasicCompactionEngine from '@deepseek-ai/dsh-compaction-basic'
import { resolveCompactSpec, resolveTargetPolicy } from '../src/config.ts'
import ToolResultPruner from '@deepseek-ai/dsh-compaction-tool-result-pruner'
import { checkpoint } from './checkpoint-fixture.ts'

let root: string | undefined
let context: Context | undefined
let fixture!: Context

afterEach(async () => {
  await fixture?.fiber.dispose()
  await context?.fiber.dispose()
  context = undefined
  if (root !== undefined) await rm(root, { recursive: true, force: true })
  root = undefined
})

async function loadYaml(lines: readonly string[]): Promise<Context> {
  root = await mkdtemp(join(tmpdir(), 'dsh-token-meter-loader-'))
  const configPath = join(root, 'cordis.yml')
  await writeFile(configPath, [...lines, ''].join('\n'))

  context = new Context()
  context.baseUrl = pathToFileURL(root).href + '/'
  await context.plugin(Loader)
  fixture = new Context()
  await fixture.plugin(MemorySessionDataService)
  await fixture.plugin(SessionStore)
  await fixture.plugin(SessionProjectionRegistry)
  await fixture.plugin(TokenMeter)
  context.loader.builtins.include = Include
  const modules = new Map<string, unknown>([
    ['@deepseek-ai/dsh-llm', LlmRuntime],
    ['@deepseek-ai/dsh-session-store', SessionStore],
    ['@deepseek-ai/dsh-session-data-persisted', PersistedSessionDataService],
    ['@deepseek-ai/dsh-session-projection', SessionProjectionRegistry],
    ['@deepseek-ai/dsh-token-meter', TokenMeter],
    ['@deepseek-ai/dsh-compaction-tool-result-pruner', ToolResultPruner],
    ['@deepseek-ai/dsh-compaction-basic', BasicCompactionEngine],
  ])
  context.loader.internal = {
    version: 'v2',
    async import(specifier: string) {
      if (!modules.has(specifier)) throw new Error(`unexpected Loader import: ${specifier}`)
      return modules.get(specifier)
    },
  } as unknown as NonNullable<typeof context.loader.internal>
  await context.loader.create({
    name: 'cordis:include',
    config: { path: pathToFileURL(configPath).href },
  })
  await context.loader.await()
  return context
}

describe('real Loader composition', () => {
  it.each(['text', 'native'] as const)('compresses a usage-inflated %s context once and recalibrates the next request', async (mode) => {
    const loaded = await loadYaml([
      "- name: '@deepseek-ai/dsh-llm'", "- name: '@deepseek-ai/dsh-session-store'",
      "- name: '@deepseek-ai/dsh-session-data-persisted'",
      "- name: '@deepseek-ai/dsh-session-projection'", "- name: '@deepseek-ai/dsh-token-meter'",
      "- name: '@deepseek-ai/dsh-compaction-basic'", '  config:',
      '    headroomTokens: 16384', '    maxTokens: 16384', '    retainTokens: 20000', '    pressureConfirmations: 1',
    ])
    const calls: GenerateOptions[] = []
    class SummaryProvider extends LlmAdapter {
      override resolveModel(provider: string, model: string): Promise<LlmResolvedModelInfo> {
        return Promise.resolve({ provider, id: model, name: model,
          ...mode === 'native' ? { nativeCompaction: 'openai-responses' as const } : {},
          context: { contextWindow: 256000, compactionThresholdTokens: 220000 }, maxOutputTokens: 16384 })
      }
      override async * stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
        calls.push(options)
        if (mode === 'native') {
          yield { type: 'block-start', index: 0, blockType: 'native-context' }
          yield { type: 'block-end', index: 0, block: { type: 'native-context', protocol: 'openai-responses',
            provider: options.provider, model: options.model, tokens: 100,
            output: [{ type: 'context_compaction', encrypted_content: 'fixture' }] } }
        } else {
          yield { type: 'block-start', index: 0, blockType: 'text' }
          yield { type: 'block-end', index: 0, block: { type: 'text', text: checkpoint } }
        }
        yield { type: 'finish', reason: { kind: 'stop' } }
      }
    }
    const route = { provider: 'same-route', model: 'same-model' }
    loaded.llm.registerAdapter([route.provider], new SummaryProvider())
    const session = await createUnpublishedSession(fixture, { id: SessionId(`loader-reprice-${mode}`) })
    session.append('turn/start', { turn: 1 })
    const original = session.append('user/message', createUserMessage({ source: { kind: 'user' },
      content: [{ type: 'text', text: 'historical task detail '.repeat(1000) }] }), { surfaceOp: 'append' })
    session.append('user/message', createUserMessage({ source: { kind: 'user' },
      content: [{ type: 'text', text: 'recent task detail '.repeat(300) }] }), { surfaceOp: 'append' })
    session.append('step/start', { turn: 1, step: 1 })
    session.append('request/header', { header: { config: route }, reason: 'initial' })
    session.append('request/context', { ...route, contextWindow: 256000 })
    session.append('assistant/message', { turn: 1, step: 1, stream: [], usage: { inputTokens: 232944, outputTokens: 0 },
      message: createAssistantMessage({ content: [], source: route }) }, { surfaceOp: 'append' })
    session.append('step/end', { turn: 1, step: 1 })
    session.append('turn/end', { turn: 1, reason: { kind: 'completed' } })
    session.append('turn/start', { turn: 2 })
    const owner = modelAgent(session, route, loaded)
    installModelSelectionOverride(loaded, () => route)
    for (const step of [1, 2]) {
      await agentEvents(loaded, owner).waterfall('agent/pre-step', {
        turn: 2, step, messages: [], signal: new AbortController().signal, modelSelection: route,
      }, () => Promise.resolve({ kind: 'enter' as const, messages: [] }))
    }
    expect(calls).toHaveLength(1)
    expect(calls[0]).toMatchObject({ ...route, purpose: 'compaction' })
    expect(loaded.tokenMeter.measure(session).totalTokens).toBeLessThan(20000)
    const projections = fixture.sessionProjections.getProjections(session, ['contextPressure', 'tokenUsage']).values
    expect({ requests: calls.length, before: projections.contextPressure?.lastCompaction?.beforeTokens,
      reestimated: loaded.tokenMeter.measure(session).baseline.kind,
      belowRetainedBudget: loaded.tokenMeter.measure(session).totalTokens < 20000,
    }).toMatchInlineSnapshot(`
      {
        "before": 232944,
        "belowRetainedBudget": true,
        "reestimated": "estimated",
        "requests": 1,
      }
    `)
    expect(projections.contextPressure?.lastCompaction?.beforeTokens).toBe(232944)
    expect(projections.contextPressure?.projectedTokens).toBe(loaded.tokenMeter.measure(session).totalTokens)
    expect(session.eventAt(original.seq)).toEqual(original)
    expect(projections.tokenUsage?.uncachedInputTokens).toBe(232944)
    session.append('step/start', { turn: 2, step: 2 })
    session.append('assistant/message', { turn: 2, step: 2, stream: [], usage: { inputTokens: 12000, outputTokens: 0 },
      message: createAssistantMessage({ content: [], source: route }) }, { surfaceOp: 'append' })
    session.append('step/end', { turn: 2, step: 2 })
    expect(loaded.tokenMeter.measure(session).totalTokens).toBe(12000)
    expect(fixture.sessionProjections.getProjections(session, ['contextPressure']).values.contextPressure?.projectedTokens).toBe(12000)
  })

  it('records the last answering route when a restored session has a later unanswered header', async () => {
    const loaded = await loadYaml([
      "- name: '@deepseek-ai/dsh-llm'", "- name: '@deepseek-ai/dsh-session-store'",
      "- name: '@deepseek-ai/dsh-session-data-persisted'",
      "- name: '@deepseek-ai/dsh-session-projection'", "- name: '@deepseek-ai/dsh-token-meter'",
      "- name: '@deepseek-ai/dsh-compaction-basic'", '  config:', '    auto: false', '    maxTokens: 1024',
    ])
    const calls: Array<{ provider: string; model: string; purpose: GenerateOptions['purpose'] }> = []
    class SummaryProvider extends LlmAdapter {
      override async * stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
        calls.push({ provider: options.provider, model: options.model, purpose: options.purpose })
        yield { type: 'block-start', index: 0, blockType: 'text' }
        yield { type: 'block-end', index: 0, block: { type: 'text', text: checkpoint } }
        yield { type: 'finish', reason: { kind: 'stop' } }
      }
    }
    loaded.llm.registerAdapter(['big', 'small'], new SummaryProvider())
    const recorded = await createUnpublishedSession(fixture, { id: SessionId('loader-answered-recording') })
    recorded.append('turn/start', { turn: 1 })
    recorded.append('user/message', createUserMessage({ source: { kind: 'user' },
      content: [{ type: 'text', text: 'synthetic historical detail '.repeat(500) }] }), { surfaceOp: 'append' })
    recorded.append('step/start', { turn: 1, step: 1 })
    recorded.append('request/header', { header: { config: { provider: 'big', model: 'big' } }, reason: 'initial' })
    recorded.append('assistant/message', { stream: [], turn: 1, step: 1,
      message: createAssistantMessage({ content: [{ type: 'text', text: 'earlier answer' }],
        source: { provider: 'big', model: 'big' } }),
    }, { surfaceOp: 'append' })
    recorded.append('step/end', { turn: 1, step: 1 })
    recorded.append('turn/end', { turn: 1, reason: { kind: 'completed' } })
    recorded.append('request/header', { header: { config: { provider: 'small', model: 'small' } }, reason: 'change' })
    const restored = await createUnpublishedSession(fixture, { id: SessionId('loader-answered-restored'), seed: recorded.snapshotEvents() })
    restored.append('turn/start', { turn: 2 })
    const owner = modelAgent(restored, { provider: 'small', model: 'small' }, loaded)
    const nodes = [...restored.surface.nodes]

    await loaded.compaction.compactRegion(nodes[0]!, nodes[1]!, owner)

    const summary = restored.snapshotEvents().findLast(event => event.type === 'compaction/summary')
    if (summary?.type !== 'compaction/summary') throw new Error('expected a committed summary')
    expect({ calls, summary: { provider: summary.data.provider, model: summary.data.model, llmStreamCall: summary.data.llmStreamCall },
      header: restored.requestHeader()?.config, selected: owner.model.current(),
    }).toMatchInlineSnapshot(`
      {
        "calls": [
          {
            "model": "big",
            "provider": "big",
            "purpose": "compaction",
          },
        ],
        "header": {
          "model": "small",
          "provider": "small",
        },
        "selected": {
          "model": "small",
          "provider": "small",
        },
        "summary": {
          "llmStreamCall": true,
          "model": "big",
          "provider": "big",
        },
      }
    `)
  })

  it.each([1, 3])('summarizes restored native history after %s routed pressure confirmations', async (confirmations) => {
    const loaded = await loadYaml([
      "- name: '@deepseek-ai/dsh-llm'", "- name: '@deepseek-ai/dsh-session-store'",
      "- name: '@deepseek-ai/dsh-session-data-persisted'",
      "- name: '@deepseek-ai/dsh-session-projection'", "- name: '@deepseek-ai/dsh-token-meter'",
      "- name: '@deepseek-ai/dsh-compaction-basic'", '  config:',
      '    headroomTokens: 16384', '    maxTokens: 16384', '    retainTokens: 20000',
      `    pressureConfirmations: ${confirmations}`,
    ])
    const calls: GenerateOptions[] = []
    class SummaryProvider extends LlmAdapter {
      override resolveModel(provider: string, model: string): Promise<LlmResolvedModelInfo> {
        return Promise.resolve({ provider, id: model, name: model,
          context: { contextWindow: 256000, compactionThresholdTokens: 220000 }, maxOutputTokens: 16384 })
      }
      override async * stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
        calls.push(options)
        yield { type: 'block-start', index: 0, blockType: 'text' }
        yield { type: 'block-end', index: 0, block: { type: 'text', text: checkpoint } }
        yield { type: 'finish', reason: { kind: 'stop' } }
      }
    }
    loaded.llm.registerAdapter(['current-run'], new SummaryProvider())
    const session = await createUnpublishedSession(fixture, { id: SessionId('loader-restored-history') })
    session.append('turn/start', { turn: 1 })
    const original = session.append('user/message', createUserMessage({
      content: [{ type: 'text', text: 'recorded detail '.repeat(2700) }], source: { kind: 'user' },
    }), { surfaceOp: 'append' })
    session.append('user/message', createUserMessage({ source: { kind: 'user' },
      content: [{ type: 'native-context', protocol: 'openai-responses', provider: 'old-native', model: 'old-model',
        output: [{ type: 'compaction', encrypted_content: 'fixture' }], tokens: 100 }],
    }), { surfaceOp: { op: 'replace', startSeq: original.seq, endSeq: original.seq }, sourceEventSeqs: [original.seq] })
    session.append('user/message', createUserMessage({
      content: [{ type: 'text', text: 'recent detail '.repeat(650) }], source: { kind: 'user' },
    }), { surfaceOp: 'append' })
    session.append('step/start', { turn: 1, step: 1 })
    session.append('request/header', { header: { config: { provider: 'retired-run', model: 'text-model' } }, reason: 'initial' })
    session.append('assistant/message', { turn: 1, step: 1, stream: [],
      message: createAssistantMessage({ content: [], source: { provider: 'retired-run', model: 'text-model' } }),
      usage: { inputTokens: 228000, outputTokens: 1 },
    }, { surfaceOp: 'append' })
    session.append('step/end', { turn: 1, step: 1 })
    session.append('turn/end', { turn: 1, reason: { kind: 'completed' } })
    session.append('turn/start', { turn: 2 })
    const options = { provider: 'current-run', model: 'text-model' }
    const owner = modelAgent(session, options, loaded)
    installModelSelectionOverride(loaded, () => ({ provider: 'current-run', model: 'text-model' }))
    expect(loaded.tokenMeter.measure(session)).toMatchObject({ baseline: { kind: 'usage' }, totalTokens: 228001 })
    for (let step = 1; step <= confirmations; step += 1) {
      await agentEvents(loaded, owner).waterfall('agent/pre-step', {
        turn: 2, step, messages: [], signal: new AbortController().signal, modelSelection: options,
      }, () => Promise.resolve({ kind: 'enter' as const, messages: [] }))
      expect(calls).toHaveLength(step < confirmations ? 0 : 1)
    }
    expect(calls).toHaveLength(1)
    expect(calls[0]).toMatchObject({ provider: 'current-run', model: 'text-model', purpose: 'compaction', maxTokens: 16384 })
    expect(session.snapshotEvents().findLast(event => event.type === 'compaction/end')?.data).not.toHaveProperty('error')
    expect(session.deriveMessages().some(message => message.content.some(block => block.type === 'native-context'))).toBe(false)
    expect(loaded.tokenMeter.measure(session).totalTokens).toBeLessThan(220000)
    expect(session.eventAt(original.seq)).toEqual(original)
  })
  it('settles a native checkpoint once after replacing a retired run route', async () => {
    const loaded = await loadYaml([
      "- name: '@deepseek-ai/dsh-llm'", "- name: '@deepseek-ai/dsh-session-store'",
      "- name: '@deepseek-ai/dsh-session-data-persisted'",
      "- name: '@deepseek-ai/dsh-session-projection'", "- name: '@deepseek-ai/dsh-token-meter'",
      "- name: '@deepseek-ai/dsh-compaction-basic'", '  config:',
      '    headroomTokens: 16384', '    maxTokens: 16384', '    retainTokens: 20000',
      '    pressureConfirmations: 1',
    ])
    const calls: GenerateOptions[] = []
    const session = await createUnpublishedSession(fixture, { id: SessionId('loader-native-current-route') })
    class NativeProvider extends LlmAdapter {
      override nativeReplayIdentity(): string { return 'stable-route' }
      override resolveModel(provider: string, model: string): Promise<LlmResolvedModelInfo> {
        return Promise.resolve({ provider, id: model, name: model, nativeCompaction: 'openai-responses',
          context: { contextWindow: 256000, compactionThresholdTokens: 220000 }, maxOutputTokens: 16384 })
      }
      override async * stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
        calls.push(options)
        yield { type: 'block-start', index: 0, blockType: 'native-context' }
        yield { type: 'block-end', index: 0, block: { type: 'native-context', protocol: 'openai-responses',
          provider: options.provider, model: options.model, sessionId: session.id, replayIdentity: 'stable-route',
          tokens: 100, output: [{ type: 'compaction', encrypted_content: 'fixture' }] } }
        yield { type: 'finish', reason: { kind: 'stop' } }
      }
    }
    loaded.llm.registerAdapter(['current-run'], new NativeProvider())
    session.append('turn/start', { turn: 1 })
    const original = session.append('user/message', createUserMessage({
      content: [{ type: 'text', text: 'recorded detail '.repeat(2700) }], source: { kind: 'user' },
    }), { surfaceOp: 'append' })
    session.append('user/message', createUserMessage({
      content: [{ type: 'text', text: 'recent detail '.repeat(650) }], source: { kind: 'user' },
    }), { surfaceOp: 'append' })
    session.append('step/start', { turn: 1, step: 1 })
    session.append('request/header', { header: { config: { provider: 'retired-run', model: 'text-model' } }, reason: 'initial' })
    session.append('assistant/message', { turn: 1, step: 1, stream: [],
      message: createAssistantMessage({ content: [], source: { provider: 'retired-run', model: 'text-model' } }),
      usage: { inputTokens: 240492, outputTokens: 380 },
    }, { surfaceOp: 'append' })
    session.append('step/end', { turn: 1, step: 1 })
    session.append('turn/end', { turn: 1, reason: { kind: 'completed' } })
    session.append('turn/start', { turn: 2 })
    const options = { provider: 'current-run', model: 'text-model' }
    const owner = modelAgent(session, options, loaded)
    installModelSelectionOverride(loaded, () => ({ provider: 'current-run', model: 'text-model' }))
    await agentEvents(loaded, owner).waterfall('agent/pre-step', {
      turn: 2, step: 1, messages: [], signal: new AbortController().signal, modelSelection: options,
    }, () => Promise.resolve({ kind: 'enter' as const, messages: [] }))
    expect(calls).toHaveLength(1)
    expect(calls[0]).toMatchObject({ provider: 'current-run', model: 'text-model', nativeCompaction: true })
    expect(session.snapshotEvents().filter(event => event.type === 'compaction/start')).toHaveLength(1)
    expect(session.snapshotEvents().findLast(event => event.type === 'compaction/end')?.data).not.toHaveProperty('error')
    expect(loaded.tokenMeter.measure(session, { config: { provider: 'current-run', model: 'text-model' } }).totalTokens)
      .toBeLessThan(20000)
    expect(session.eventAt(original.seq)).toEqual(original)
  })
  it.each(['minimal', 'standard'])('bounds the shipped %s summary and tail without selecting another model', async (preset) => {
    const source = await readFile(new URL(`../../../bundle/web-app/presets/${preset}.patch.yml`, import.meta.url), 'utf8')
    const start = source.indexOf('              - id: compaction-basic\n')
    const end = source.indexOf('              - id: command-compact\n', start)
    const stanza = source.slice(start, end).split('\n')
      .map(line => line.startsWith('              ') ? line.slice(14) : line)
    const loaded = await loadYaml([
      "- name: '@deepseek-ai/dsh-llm'",
      "- name: '@deepseek-ai/dsh-session-store'",
      "- name: '@deepseek-ai/dsh-session-data-persisted'",
      "- name: '@deepseek-ai/dsh-session-projection'",
      "- name: '@deepseek-ai/dsh-token-meter'",
      ...stanza,
    ])
    const engine = loaded.compaction as BasicCompactionEngine
    const policy = resolveTargetPolicy(engine.config, { provider: 'route', model: 'conversation-model' })
    expect(policy).toMatchObject({ maxTokens: 16384, headroomTokens: 16384, retainTokens: 20000,
      summarizationProvider: '', summarizationModel: '' })
    expect(resolveCompactSpec(policy, 1000000, 128000, 220000))
      .toMatchObject({ thresholdTokens: 220000, retainTokens: 20000, maxTokens: 16384 })
    expect(resolveCompactSpec(policy, 128000, 32000, 110000).thresholdTokens).toBe(79616)
  })

  it('loads the shipped token-meter, pruning, and compaction-basic YAML order', async () => {
    const loaded = await loadYaml([
      "- name: '@deepseek-ai/dsh-llm'",
      "- name: '@deepseek-ai/dsh-session-store'",
      "- name: '@deepseek-ai/dsh-session-data-persisted'",
      "- name: '@deepseek-ai/dsh-session-projection'",
      "- name: '@deepseek-ai/dsh-token-meter'",
      "- name: '@deepseek-ai/dsh-compaction-tool-result-pruner'",
      '  config:',
      '    thresholdChars: 100',
      '    headChars: 20',
      '    tailChars: 10',
      "- name: '@deepseek-ai/dsh-compaction-basic'",
      '  config:',
      '    thresholdRatio: 0.5',
      '    headroomTokens: 4000',
      '    modelPolicies:',
      '      - provider: mock',
      '        model: small',
      '        headroomTokens: 0',
      '        maxTokens: 32',
      '    retainRatio: 0.125',
      '    pressureConfirmations: 2',
      '    auto: false',
    ])

    const unloaded = [...loaded.loader.entries()]
      .filter(entry => entry.fiber === undefined && !entry.disabled)
      .map(entry => entry.options.name)
    expect(unloaded).toEqual([])
    expect(loaded.get('toolResultPruner')).toBeInstanceOf(ToolResultPruner)
    expect(loaded.get('compaction')).toBeInstanceOf(BasicCompactionEngine)
    expect((loaded.compaction as BasicCompactionEngine).config).toMatchObject({
      thresholdRatio: 0.5,
      headroomTokens: 4000,
      modelPolicies: [{ provider: 'mock', model: 'small', headroomTokens: 0, maxTokens: 32 }],
      retainRatio: 0.125,
      pressureConfirmations: 2,
      auto: false,
    })
  })

  it('rejects stale token-meter config after Schemastery normalization', async () => {
    context = new Context()
    await context.plugin(PersistedSessionDataService)
    await context.plugin(SessionProjectionRegistry)
    await expect(context.plugin(TokenMeter, {
      contextWindow: 4096,
    } as never)).rejects.toThrow(/TokenMeterConfig: unknown key "contextWindow"/)
  })

  it('rejects stale compaction-basic config after Schemastery normalization', async () => {
    context = new Context()
    await context.plugin(LlmRuntime)
    await context.plugin(SessionStore)
    await context.plugin(PersistedSessionDataService)
    await context.plugin(SessionProjectionRegistry)
    await context.plugin(TokenMeter)
    await expect(context.plugin(BasicCompactionEngine, {
      models: { legacy: { thresholdRatio: 0.5 } },
    } as never)).rejects.toThrow(/BasicCompactionConfig: unknown key "models"/)
  })

  it('rejects a capacity-independent merged ratio conflict during plugin load', async () => {
    context = new Context()
    await context.plugin(LlmRuntime)
    await context.plugin(SessionStore)
    await context.plugin(PersistedSessionDataService)
    await context.plugin(SessionProjectionRegistry)
    await context.plugin(TokenMeter)
    await expect(context.plugin(BasicCompactionEngine, {
      retainRatio: 0.2,
      modelPolicies: [{
        provider: 'test-provider',
        model: 'test-model',
        thresholdRatio: 0.1,
      }],
    })).rejects.toThrow(/modelPolicies\[0\]: retainRatio \(0.2\).*thresholdRatio \(0.1\)/)
  })

  it('rejects an incomplete model-policy summarization pair during plugin load', async () => {
    context = new Context()
    await context.plugin(LlmRuntime)
    await context.plugin(SessionStore)
    await context.plugin(PersistedSessionDataService)
    await context.plugin(SessionProjectionRegistry)
    await context.plugin(TokenMeter)
    await expect(context.plugin(BasicCompactionEngine, {
      summarizationProvider: 'default-provider',
      summarizationModel: 'default-model',
      modelPolicies: [{
        provider: 'test-provider',
        model: 'test-model',
        summarizationModel: '',
      }],
    })).rejects.toThrow(/modelPolicies\[0\].*must be set together/)
  })
})
