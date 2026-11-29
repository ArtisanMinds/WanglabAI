/** Native Responses overflow through manual compaction and the following turn. */
import { Context } from '@deepseek-ai/cordis'
import { mountAgentLoopTestDependencies, mountAgentLoopTestHarness } from '@deepseek-ai/dsh-agent-loop-testkit'
import BasicCompaction from '@deepseek-ai/dsh-compaction-basic'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import * as LlmPiAi from '@deepseek-ai/dsh-llm-pi-ai'
import { SessionId } from '@deepseek-ai/dsh-session'
import TokenMeter from '@deepseek-ai/dsh-token-meter'
import { afterEach, expect, it, onTestFinished, vi } from 'vitest'
import { closeMockServers, mockServer } from '../../../llm/llm-pi-ai/tests/mock-server.ts'

afterEach(async () => {
  await closeMockServers()
  vi.unstubAllEnvs()
})

function answer(id: string, text: string) {
  const message = { type: 'message', id: `msg_${id}`, role: 'assistant', content: [{ type: 'output_text', text }] }
  return { events: [
    { type: 'response.output_item.added', output_index: 0, item: { ...message, content: [] } },
    { type: 'response.content_part.added', output_index: 0, content_index: 0, part: { type: 'output_text', text: '' } },
    { type: 'response.output_text.delta', output_index: 0, content_index: 0, delta: text },
    { type: 'response.output_item.done', output_index: 0, item: message },
    { type: 'response.completed', response: { id, status: 'completed', output: [message], usage: { input_tokens: 1000, output_tokens: 8 } } },
  ].map(event => JSON.stringify(event)) }
}

it('shortens native compaction after HTTP and streaming context rejections and keeps the newer turns', async () => {
  const older = 'Original source details. '.repeat(100)
  const later = 'Keep these newer source details verbatim.'
  const latest = 'Keep this latest message verbatim.'
  const error = { code: 'context_length_exceeded', message: 'The input exceeds the model context window.' }
  const nativeCheckpoint = { type: 'compaction', encrypted_content: 'opaque-checkpoint' }
  const upstream = await mockServer([
    answer('old', 'Old answer.'),
    answer('later', 'Later answer.'),
    answer('latest', 'Latest answer.'),
    { status: 400, body: JSON.stringify({ error }) },
    { events: [JSON.stringify({ type: 'response.failed', response: { error } })] },
    { body: JSON.stringify({ output: [nativeCheckpoint] }) },
    answer('next', 'Continuation answer.'),
  ])
  const ctx = new Context()
  onTestFinished(() => ctx.fiber.dispose())
  vi.stubEnv('DSH_NATIVE_COMPACTION_FIXTURE_KEY', 'fixture-key')
  await mountAgentLoopTestDependencies(ctx)
  const provider = 'fixture-responses'
  const model = 'gpt-5.5'
  await ctx.plugin(LlmPiAi, { providers: { [provider]: {
    api: 'openai-responses', baseURL: upstream.url, apiKeyEnv: 'DSH_NATIVE_COMPACTION_FIXTURE_KEY',
    models: [{ id: model, contextWindow: 256_000, maxTokens: 1024 }],
  } } })
  await ctx.plugin(TokenMeter)
  await ctx.plugin(BasicCompaction, { auto: false })
  const harness = await mountAgentLoopTestHarness(ctx)
  const agent = await harness.create(SessionId('native-overflow'), { provider, model })
  const followup = async (text: string) => {
    agent.followup(createUserMessage({ content: [{ type: 'text', text }], source: { kind: 'user' } }))
    await agent.whenIdle()
  }
  await followup(older)
  await followup(later)
  await followup(latest)
  expect(upstream.requests).toHaveLength(3)

  expect(await ctx.compaction.compactNow(agent, new AbortController().signal)).not.toBeNull()

  expect(upstream.requests).toHaveLength(6)
  const attempts = upstream.requests.slice(3).map(request => JSON.stringify(request))
  for (const request of attempts) {
    expect(request).toContain(older)
    expect(request).toContain('compaction_trigger')
  }
  expect(attempts.map(request => request.includes(latest))).toEqual([true, false, false])
  expect(attempts.map(request => request.includes(later))).toEqual([true, true, false])
  expect(agent.session.snapshotEvents().filter(event => event.type.startsWith('compaction/')).map(event => event.type))
    .toEqual(['compaction/start', 'compaction/summary', 'compaction/end'])

  await followup('Please continue.')
  expect(upstream.paths).toEqual(Array.from({ length: 7 }, () => '/responses'))
  const continued = JSON.stringify(upstream.requests.at(-1))
  expect(continued).toContain(nativeCheckpoint.encrypted_content)
  expect(continued).toContain(later)
  expect(continued).toContain(latest)
  expect(continued).toContain('Please continue.')
  expect(continued).not.toContain(older)
  expect(agent.session.snapshotEvents().at(-1)).toMatchObject({ type: 'turn/end', data: { reason: { kind: 'completed' } } })
})
