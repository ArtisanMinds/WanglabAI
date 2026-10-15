import { describe, expect, it } from 'vitest'
import type { Model, SimpleStreamOptions, ThinkingLevel } from '@earendil-works/pi-ai'
import { streamSimple as streamGoogle } from '@earendil-works/pi-ai/api/google-generative-ai'
import { streamSimple as streamVertex } from '@earendil-works/pi-ai/api/google-vertex'
import { normalizeContext } from '@earendil-works/pi-ai/utils/transcript'

type GoogleApi = 'google-generative-ai' | 'google-vertex'

function declaredModel<A extends GoogleApi>(api: A, id: string): Model<A> {
  return {
    id, name: id, api, provider: 'test-google', baseUrl: 'https://example.invalid/v1beta',
    reasoning: true, input: ['text'], contextWindow: 128000, maxTokens: 4096,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    thinkingLevelMap: {
      off: null, minimal: null, low: 'low', medium: 'medium', high: 'high', xhigh: null, max: null,
    },
  }
}

const context = normalizeContext({ messages: [{ role: 'user', content: 'Hello', timestamp: 0 }] })

async function capture(api: GoogleApi, id: string, reasoning?: ThinkingLevel): Promise<unknown> {
  let payload: unknown
  const options: SimpleStreamOptions = {
    apiKey: 'test-key',
    ...reasoning === undefined ? {} : { reasoning },
    onPayload(request) {
      payload = request
      throw new Error('Captured before HTTP request')
    },
  }
  const stream = api === 'google-generative-ai'
    ? streamGoogle(declaredModel(api, id), context, options)
    : streamVertex(declaredModel(api, id), context, options)
  const result = await stream.result()
  expect(result.errorMessage).toContain('Captured before HTTP request')
  return payload
}

describe.each(['google-generative-ai', 'google-vertex'] as const)('%s declared thinking levels', (api) => {
  it.each(['gemini-3.1-pro-preview', 'gemini-3.8-flash', 'gemini-4-argon'])(
    'preserves the declared medium level for %s', async (id) => {
      expect(await capture(api, id, 'medium')).toMatchObject({
        config: { thinkingConfig: { includeThoughts: true, thinkingLevel: 'MEDIUM' } },
      })
    },
  )

  it('uses the lowest declared level when reasoning is omitted', async () => {
    expect(await capture(api, 'gemini-4-argon')).toMatchObject({
      config: { thinkingConfig: { thinkingLevel: 'LOW' } },
    })
  })
})
