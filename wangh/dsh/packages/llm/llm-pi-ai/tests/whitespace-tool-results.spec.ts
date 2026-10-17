import { describe, expect, it } from 'vitest'
import type { Model, StreamOptions } from '@earendil-works/pi-ai'
import { stream as streamCompletions } from '@earendil-works/pi-ai/api/openai-completions'
import { stream as streamResponses } from '@earendil-works/pi-ai/api/openai-responses'
import { stream as streamGoogle } from '@earendil-works/pi-ai/api/google-generative-ai'
import { stream as streamVertex } from '@earendil-works/pi-ai/api/google-vertex'
import { normalizeContext } from '@earendil-works/pi-ai/utils/transcript'

type Api = 'openai-completions' | 'openai-responses' | 'google-generative-ai' | 'google-vertex'

function declaredModel<A extends Api>(api: A): Model<A> {
  return {
    id: 'gemini-3-pro-preview', name: 'test', api, provider: 'test',
    baseUrl: 'http://127.0.0.1:9', reasoning: false, input: ['text', 'image'],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }, contextWindow: 8192, maxTokens: 1024,
  }
}

const image = { type: 'image' as const, data: 'aGVsbG8=', mimeType: 'image/png' }

describe.each(['openai-completions', 'openai-responses', 'google-generative-ai', 'google-vertex'] as const)(
  '%s tool result text', (api) => {
    it.each([
      { text: '', isError: false, withImage: false },
      { text: '\r\n', isError: false, withImage: false },
      { text: ' \n\t', isError: false, withImage: false },
      { text: '\r\n', isError: true, withImage: false },
      { text: ' \n\t', isError: false, withImage: true },
      { text: ' \n\t', isError: true, withImage: true },
      { text: '', isError: false, withImage: true, omitText: true },
      { text: ' \nactual output\t ', isError: false, withImage: false },
    ])('serializes $text with error=$isError and image=$withImage', async ({ text, isError, withImage, omitText }) => {
      const model = declaredModel(api)
      const context = normalizeContext({ messages: [
        { role: 'user', content: 'Run the tool', timestamp: 0 },
        {
          role: 'assistant', api, provider: model.provider, model: model.id,
          content: [{ type: 'toolCall', id: 'call_1', name: 'read', arguments: {} }],
          stopReason: 'toolUse', timestamp: 0,
          usage: {
            input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
            cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
          },
        },
        {
          role: 'toolResult', toolCallId: 'call_1', toolName: 'read', isError, timestamp: 0,
          content: [...omitText ? [] : [{ type: 'text' as const, text }], ...withImage ? [image] : []],
        },
      ] })
      const original = JSON.stringify(context)
      let payload: unknown
      const options: StreamOptions = {
        apiKey: 'test-key', maxRetries: 0,
        onPayload(value) {
          payload = value
          throw new Error('Captured request before transport')
        },
      }
      const stream = api === 'openai-completions' ? streamCompletions(declaredModel(api), context, options)
        : api === 'openai-responses' ? streamResponses(declaredModel(api), context, options)
          : api === 'google-generative-ai' ? streamGoogle(declaredModel(api), context, options)
            : streamVertex(declaredModel(api), context, options)
      expect((await stream.result()).errorMessage).toContain('Captured request before transport')

      const output = text.includes('actual output') ? text
        : withImage ? '(see attached image)' : '(no tool output)'
      if (api === 'openai-completions') {
        expect(payload).toHaveProperty('messages[2].role', 'tool')
        expect(payload).toHaveProperty('messages[2].content', output)
      } else if (api === 'openai-responses') {
        expect(payload).toHaveProperty('input[2].type', 'function_call_output')
        expect(payload).toHaveProperty('input[2].output', withImage
          ? [{ type: 'input_image', detail: 'auto', image_url: `data:image/png;base64,${image.data}` }] : output)
      } else {
        const value = !withImage && !text.includes('actual output') ? '' : output
        expect(payload).toHaveProperty('contents[2].parts[0].functionResponse.response',
          isError ? { error: value } : { output: value })
      }
      if (withImage) expect(JSON.stringify(payload)).toContain(image.data)
      expect(JSON.stringify(context)).toBe(original)
    })
  },
)
