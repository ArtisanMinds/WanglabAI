import { afterEach, describe, expect, it } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import { AttachmentId, AttachmentStore, ImageVariantId } from '@deepseek-ai/dsh-attachment'
import type { ImageAttachmentRef, RequestImageAttachment, SaveImageAttachment, StoredImageAttachment } from '@deepseek-ai/dsh-attachment'
import LlmRuntime, { CONTEXT_WINDOW_EXCEEDED_CODE, IMAGE_OFFLOAD_REQUIRED_CODE, createUserMessage } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions, StreamChunk } from '@deepseek-ai/dsh-llm'
import { PiAiAdapter } from '../src/adapter.ts'
import { resolveProfiles } from '../src/config.ts'
import { memoryAuth } from './auth-double.ts'
import { anthropicTextEvents, closeMockServers, mockServer, textEvents } from './mock-server.ts'

afterEach(closeMockServers)

const ref: ImageAttachmentRef = {
  attachmentId: AttachmentId(`sha256:${'a'.repeat(64)}`), mediaType: 'image/png', bytes: 1, width: 1, height: 1,
}

class TestAttachments extends AttachmentStore {
  readonly imageLimits: AttachmentStore['imageLimits'] = { maxImageBytes: 1, maxImagesPerMessage: 101, maxMessageImageBytes: 101,
    maxImagePixels: 1, maxImageDimension: 1, mediaTypes: ['image/png'] }
  validateImage(_input: SaveImageAttachment): Promise<void> { throw new Error('unused') }
  saveImage(_input: SaveImageAttachment): Promise<ImageAttachmentRef> { throw new Error('unused') }
  readImage(value: ImageAttachmentRef): Promise<StoredImageAttachment> {
    return Promise.resolve({ ref: value, data: Uint8Array.of(1) })
  }
  override readImageRequest(value: ImageAttachmentRef): Promise<RequestImageAttachment> {
    return Promise.resolve({ variantId: ImageVariantId(`sha256:${'b'.repeat(64)}`), attachment: value,
      data: Uint8Array.of(1), mediaType: value.mediaType, bytes: 1, width: 1, height: 1,
      depth: 'uchar', space: 'srgb', hasAlpha: false })
  }
}

async function collect(adapter: PiAiAdapter, options: GenerateOptions): Promise<StreamChunk[]> {
  const ctx = new Context()
  new LlmRuntime(ctx)
  ctx.llm.registerAdapter([options.provider], adapter)
  const chunks: StreamChunk[] = []
  try {
    for await (const chunk of ctx.llm.stream(options)) chunks.push(chunk)
  } finally {
    await ctx.fiber.dispose()
  }
  return chunks
}

describe('Provider context and output budget', () => {
  it('sends a long multimodal summary with the requested output budget', async () => {
    const server = await mockServer([{ events: textEvents }])
    const adapter = new PiAiAdapter({
      profiles: () => resolveProfiles({ gateway: { api: 'openai-completions', baseURL: server.url,
        models: [{ id: 'model', input: ['text', 'image'], contextWindow: 8192, maxTokens: 1024 }] } }),
      resolveApiKey: () => Promise.resolve('test-key'), auth: memoryAuth(),
      resolveAttachments: () => new TestAttachments(new Context()),
    })
    const history = 'history '.repeat(4000)
    const chunks = await collect(adapter, { provider: 'gateway', model: 'model', purpose: 'compaction',
      maxTokens: 512, messages: [createUserMessage({ source: { kind: 'user' }, content: [
        { type: 'text', text: history }, { type: 'image', attachment: ref },
      ] })] })
    expect(chunks.at(-1)).toMatchObject({ type: 'finish', reason: { kind: 'stop' } })
    expect(server.requests).toHaveLength(1)
    expect(server.requests[0]).toMatchObject({
      max_completion_tokens: 512,
      messages: [{ role: 'user', content: expect.arrayContaining([
        { type: 'text', text: history },
        { type: 'image_url', image_url: { url: 'data:image/png;base64,AQ==' } },
      ]) }],
    })
  })

  it.each(['openai-completions', 'anthropic-messages'] as const)('sends a long %s conversation with the model output cap', async (api) => {
    const server = await mockServer([{ events: api === 'anthropic-messages' ? anthropicTextEvents : textEvents }])
    const adapter = new PiAiAdapter({
      profiles: () => resolveProfiles({ gateway: { api, baseURL: server.url,
        models: [{ id: 'model', contextWindow: 8192, maxTokens: 1024 }] } }),
      resolveApiKey: () => Promise.resolve('test-key'), auth: memoryAuth(),
    })
    const chunks = await collect(adapter, { provider: 'gateway', model: 'model', maxTokens: 2048,
      system: 'system instructions '.repeat(1800), messages: [createUserMessage({
        content: [{ type: 'text', text: 'Continue' }], source: { kind: 'user' },
      })] })
    expect(chunks.at(-1)).toMatchObject({ type: 'finish', reason: { kind: 'stop' } })
    expect(server.requests).toHaveLength(1)
    expect(server.requests[0]).toMatchObject(api === 'anthropic-messages'
      ? { max_tokens: 1024 } : { max_completion_tokens: 1024 })
    await expect(adapter.resolveModel('gateway', 'model')).resolves.toMatchObject({
      context: { contextWindow: 8192 }, maxOutputTokens: 1024,
    })
  })

  it('reports the provider response when it rejects the context window', async () => {
    const server = await mockServer([{ status: 400, body: JSON.stringify({ error: {
      code: 'context_length_exceeded', message: 'This model maximum context length was exceeded.',
    } }) }])
    const adapter = new PiAiAdapter({
      profiles: () => resolveProfiles({ gateway: { api: 'openai-completions', baseURL: server.url,
        models: [{ id: 'model', contextWindow: 8192, maxTokens: 1024 }] } }),
      resolveApiKey: () => Promise.resolve('test-key'), auth: memoryAuth(),
    })
    const chunks = await collect(adapter, { provider: 'gateway', model: 'model', purpose: 'compaction',
      messages: [createUserMessage({
        content: [{ type: 'text', text: 'x'.repeat(32000) }], source: { kind: 'user' },
      })] })
    expect(server.requests).toHaveLength(1)
    expect(chunks.at(-1)).toMatchObject({ type: 'finish', reason: { kind: 'error',
      failure: { code: CONTEXT_WINDOW_EXCEEDED_CODE, message: expect.stringContaining('maximum context length was exceeded') } } })
  })

  it('reports an actual image count overflow before sending a summary', async () => {
    const server = await mockServer([])
    const adapter = new PiAiAdapter({
      profiles: () => resolveProfiles({ gateway: { api: 'openai-completions', baseURL: server.url,
        maxRequestImages: 1, imageOffloadCountQuantum: 1, models: [{ id: 'model', input: ['text', 'image'] }] } }),
      resolveApiKey: () => Promise.resolve('test-key'), auth: memoryAuth(),
      resolveAttachments: () => new TestAttachments(new Context()),
    })
    const chunks = await collect(adapter, { provider: 'gateway', model: 'model', purpose: 'compaction',
      messages: [createUserMessage({ source: { kind: 'user' }, content: [
        { type: 'image', attachment: ref }, { type: 'image', attachment: ref },
      ] })] })
    expect(chunks.at(-1)).toMatchObject({ type: 'finish', reason: { kind: 'error',
      failure: { code: IMAGE_OFFLOAD_REQUIRED_CODE, offloadImages: 1 } } })
    expect(server.requests).toHaveLength(0)
  })
})
