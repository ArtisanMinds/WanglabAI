/** Manual compaction through the production Anthropic Messages adapter. */
import { Context } from '@deepseek-ai/cordis'
import { mountAgentLoopTestDependencies, mountAgentLoopTestHarness } from '@deepseek-ai/dsh-agent-loop-testkit'
import BasicCompaction from '@deepseek-ai/dsh-compaction-basic'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import * as LlmPiAi from '@deepseek-ai/dsh-llm-pi-ai'
import { SessionId } from '@deepseek-ai/dsh-session'
import TokenMeter from '@deepseek-ai/dsh-token-meter'
import { defineContentToolFixture } from '@deepseek-ai/dsh-tool-testkit'
import { afterEach, expect, it, onTestFinished, vi } from 'vitest'
import { anthropicFrame, anthropicMessageStart, closeMockServers, mockServer } from '../../../llm/llm-pi-ai/tests/mock-server.ts'
import { checkpoint } from './checkpoint-fixture.ts'

afterEach(async () => {
  await closeMockServers()
  vi.unstubAllEnvs()
})

const toolCallId = 'toolu_context_lookup'
const toolResult = 'The historical lookup found specimen 42.'

function textResponse(text: string) {
  return { events: [
    anthropicMessageStart,
    anthropicFrame({ type: 'content_block_start', index: 0, content_block: { type: 'text', text } }),
    anthropicFrame({ type: 'content_block_stop', index: 0 }),
    anthropicFrame({ type: 'message_delta', delta: { stop_reason: 'end_turn' }, usage: { output_tokens: 1 } }),
    anthropicFrame({ type: 'message_stop' }),
  ] }
}

it.each([
  { estimated: '251.4', limit: 250 },
  { estimated: '501.4', limit: 500 },
])('shortens a manual compaction rejected at the $limit K context warning', async ({ estimated, limit }) => {
  const recent = 'Preserve this newer request verbatim.'
  const older = 'Read the historical specimen record. ' + 'Historical source detail. '.repeat(100)
  const upstream = await mockServer([
    { events: [
      anthropicMessageStart,
      anthropicFrame({ type: 'content_block_start', index: 0,
        content_block: { type: 'tool_use', id: toolCallId, name: 'lookup', input: {} } }),
      anthropicFrame({ type: 'content_block_stop', index: 0 }),
      anthropicFrame({ type: 'message_delta', delta: { stop_reason: 'tool_use' }, usage: { output_tokens: 1 } }),
      anthropicFrame({ type: 'message_stop' }),
    ] },
    textResponse('Historical record read.'),
    textResponse('Newer request recorded.'),
    { status: 400, body: JSON.stringify({ type: 'error', error: {
      type: 'invalid_request_error',
      message: `上下文预警拦截，您的上下文大概为 ${estimated}K，超过预警值 ${limit}K，请注意压缩或修改预警值`,
    } }) },
    textResponse(checkpoint),
    textResponse('Continued using the checkpoint and the newer request.'),
  ])
  const ctx = new Context()
  onTestFinished(() => ctx.fiber.dispose())
  vi.stubEnv('DSH_ANTHROPIC_COMPACTION_FIXTURE_KEY', 'fixture-key')
  await mountAgentLoopTestDependencies(ctx)
  const provider = 'fixture-claude'
  const model = 'claude-sonnet-4-6'
  await ctx.plugin(LlmPiAi, { providers: { [provider]: {
    api: 'anthropic-messages', baseURL: upstream.url, apiKeyEnv: 'DSH_ANTHROPIC_COMPACTION_FIXTURE_KEY',
    models: [{ id: model, contextWindow: 1_000_000, maxTokens: 1024 }],
  } } })
  await ctx.plugin(TokenMeter)
  ctx.effect(() => ctx.tools.register(defineContentToolFixture({
    name: 'lookup', description: 'Read the specimen record.', parameters: {},
    async execute() { return [{ type: 'text', text: toolResult }] },
  })))
  await ctx.plugin(BasicCompaction, { auto: false })
  const harness = await mountAgentLoopTestHarness(ctx)
  const agent = await harness.create(SessionId('anthropic-manual-compaction'), { provider, model })
  const followup = async (text: string) => {
    agent.followup(createUserMessage({ content: [{ type: 'text', text }], source: { kind: 'user' } }))
    await agent.whenIdle()
  }
  await followup(older)
  await followup(recent)
  expect(upstream.requests).toHaveLength(3)

  expect(await ctx.compaction.compactNow(agent, new AbortController().signal)).not.toBeNull()

  expect(upstream.requests).toHaveLength(5)
  const original = JSON.stringify(upstream.requests[3])
  const shortened = JSON.stringify(upstream.requests[4])
  for (const request of [original, shortened]) {
    expect(request).toContain('acting as a compaction engine')
    expect(request).toContain(`[Assistant tool call ${toolCallId}]`)
    expect(request).toContain(`[tool result ${toolCallId}]`)
    expect(request).toContain(toolResult)
  }
  expect(original).toContain(recent)
  expect(shortened).not.toContain(recent)
  expect(shortened.length).toBeLessThan(original.length)
  expect(agent.session.snapshotEvents().filter(event => event.type.startsWith('compaction/')).map(event => event.type))
    .toEqual(['compaction/start', 'compaction/summary', 'compaction/end'])

  await followup('Please continue.')
  expect(upstream.paths).toEqual(Array.from({ length: 6 }, () => '/v1/messages?beta=true'))
  const continued = JSON.stringify(upstream.requests[5])
  expect(continued).toContain('<compacted-summary>')
  expect(continued).toContain('Continue the requested task.')
  expect(continued).toContain(recent)
  expect(continued).toContain('Please continue.')
  expect(continued).not.toContain(older)
  expect(agent.session.snapshotEvents().at(-1)).toMatchObject({ type: 'turn/end', data: { reason: { kind: 'completed' } } })
})
