import { afterEach, describe, expect, it } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import { AttachmentId, AttachmentStore, ImageVariantId } from '@deepseek-ai/dsh-attachment'
import type { ImageAttachmentRef, RequestImageAttachment, SaveImageAttachment, StoredImageAttachment } from '@deepseek-ai/dsh-attachment'
import LlmRuntime, { createUserMessage, projectOffloadedImages, offloadedImageText } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions, StreamChunk } from '@deepseek-ai/dsh-llm'
import { PiAiAdapter } from '../src/adapter.ts'
import { resolveProfiles } from '../src/config.ts'
import { memoryAuth } from './auth-double.ts'
import { closeMockServers, mockServer, textEvents } from './mock-server.ts'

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

describe('SDK context output budget', () => {
  it('requests image offload before a summary is silently reduced to one output token', async () => {
    const server = await mockServer([{ events: textEvents }])
    const adapter = new PiAiAdapter({
      profiles: () => resolveProfiles({ gateway: { api: 'openai-completions', baseURL: server.url,
        models: [{ id: 'model', input: ['text', 'image'], contextWindow: 256000, maxTokens: 16384 }] } }),
      resolveApiKey: () => Promise.resolve('test-key'), auth: memoryAuth(),
      resolveAttachments: () => new TestAttachments(new Context()),
    })
    const content = [{ type: 'text' as const, text: 'history '.repeat(80000) },
      ...Array.from({ length: 101 }, () => ({ type: 'image' as const, attachment: ref }))]
    const options: GenerateOptions = { provider: 'gateway', model: 'model', purpose: 'compaction',
      maxTokens: 16384, messages: [createUserMessage({ content, source: { kind: 'user' } })] }
    const chunks = await collect(adapter, options)
    expect(server.requests).toHaveLength(0)
    const finish = chunks.at(-1)
    expect(finish).toMatchObject({ type: 'finish', reason: { kind: 'error',
      failure: { code: 'IMAGE_OFFLOAD_REQUIRED' } } })
    if (finish?.type !== 'finish' || finish.reason.kind !== 'error') throw new Error('expected budget failure')
    const count = finish.reason.failure.offloadImages!
    expect(count).toBeGreaterThan(0)
    expect(count).toBeLessThan(101)
    let index = 0
    const marked = options.messages.map(message => ({ ...message, content: message.content.map(block =>
      block.type === 'image' && index++ < count ? { ...block, offloaded: true as const } : block) }))
    await collect(adapter, { ...options, messages: [...projectOffloadedImages(marked, image => offloadedImageText(image))] })
    expect(server.requests).toHaveLength(1)
    expect(server.requests[0]).toMatchObject({ max_completion_tokens: 16384 })
  })

  it('reports text context exhaustion without sending a one-token conversation request', async () => {
    const server = await mockServer([{ events: textEvents }])
    const adapter = new PiAiAdapter({
      profiles: () => resolveProfiles({ gateway: { api: 'openai-completions', baseURL: server.url,
        models: [{ id: 'model', contextWindow: 8192, maxTokens: 1024 }] } }),
      resolveApiKey: () => Promise.resolve('test-key'), auth: memoryAuth(),
    })
    const chunks = await collect(adapter, { provider: 'gateway', model: 'model', messages: [createUserMessage({
      content: [{ type: 'text', text: 'x'.repeat(32000) }], source: { kind: 'user' },
    })] })
    expect(chunks.at(-1)).toMatchObject({ type: 'finish', reason: { kind: 'error',
      failure: { code: 'CONTEXT_WINDOW_EXCEEDED' } } })
    expect(server.requests).toHaveLength(0)
  })

  it('counts the system prompt in the same normalized transcript as SDK dispatch', async () => {
    const server = await mockServer([{ events: textEvents }])
    const adapter = new PiAiAdapter({
      profiles: () => resolveProfiles({ gateway: { api: 'openai-completions', baseURL: server.url,
        models: [{ id: 'model', contextWindow: 8192, maxTokens: 1024 }] } }),
      resolveApiKey: () => Promise.resolve('test-key'), auth: memoryAuth(),
    })
    const chunks = await collect(adapter, { provider: 'gateway', model: 'model',
      system: 'system instructions '.repeat(1800), messages: [] })
    expect(chunks.at(-1)).toMatchObject({ type: 'finish', reason: { kind: 'error',
      failure: { code: 'CONTEXT_WINDOW_EXCEEDED' } } })
    expect(server.requests).toHaveLength(0)
  })
})
