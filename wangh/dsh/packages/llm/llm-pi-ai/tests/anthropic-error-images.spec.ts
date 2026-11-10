import { describe, expect, it } from 'vitest'
import type { Model } from '@earendil-works/pi-ai'
import { stream } from '@earendil-works/pi-ai/api/anthropic-messages'
import { normalizeContext } from '@earendil-works/pi-ai/utils/transcript'

const model: Model<'anthropic-messages'> = {
  id: 'm', name: 'm', api: 'anthropic-messages', provider: 'test',
  baseUrl: 'http://127.0.0.1:9', reasoning: false, input: ['text', 'image'],
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }, contextWindow: 8192, maxTokens: 1024,
}

describe('Anthropic tool result images (patched pi-ai)', () => {
  it.each([true, false])('sends supported content when the tool error flag is %s', async (isError) => {
    const image = { type: 'image' as const, data: 'aGVsbG8=', mimeType: 'image/png' }
    const context = normalizeContext({ messages: [
      { role: 'user', content: 'Read the image', timestamp: 0 },
      {
        role: 'assistant', api: 'anthropic-messages', provider: 'test', model: 'm',
        content: [{ type: 'toolCall', id: 'call_1', name: 'read', arguments: {} }],
        stopReason: 'toolUse', timestamp: 0,
        usage: {
          input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
        },
      },
      {
        role: 'toolResult', toolCallId: 'call_1', toolName: 'read', isError, timestamp: 0,
        content: [{ type: 'text', text: 'Tool output' }, image],
      },
    ] })
    let payload: unknown
    for await (const event of stream(model, context, {
      apiKey: 'test-key', maxRetries: 0,
      onPayload(value) {
        payload = value
        throw new Error('Captured request before transport')
      },
    })) {
      if (event.type === 'error') expect(event.error.errorMessage).toBe('Captured request before transport')
    }
    expect(payload).toMatchObject({ messages: [
      { role: 'user' },
      { role: 'assistant' },
      { role: 'user', content: [
        {
          type: 'tool_result', tool_use_id: 'call_1', is_error: isError,
          content: isError ? 'Tool output\n(image attached after the tool results)' : [
            { type: 'text', text: 'Tool output' },
            { type: 'image', source: { type: 'base64', media_type: 'image/png', data: image.data } },
          ],
        },
        ...isError ? [
          { type: 'text' },
          { type: 'image', source: { type: 'base64', media_type: 'image/png', data: image.data } },
        ] : [],
      ] },
    ] })
    expect(context.messages.at(-1)).toMatchObject({ content: [{ type: 'text' }, image] })
  })
})
