/** OpenAI Responses server-side compaction, reusing pi-ai's message serializer. */
import { convertResponsesMessages } from '@earendil-works/pi-ai/api/openai-responses-shared'
import type { Api, Context as PiContext, Model } from '@earendil-works/pi-ai'
import { LlmError } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions, NativeContextBlock, StreamChunk, TokenUsage } from '@deepseek-ai/dsh-llm'

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Only GPT routes speaking Responses can carry the encrypted compaction item. */
export function supportsNativeCompaction(model: Model<Api>, nativeId: string): boolean {
  return model.api === 'openai-responses' && /^(?:gpt-(?:[5-9]|[1-9]\d)|codex)/i.test(nativeId)
}

/**
 * Carry opaque windows through pi-ai without asking its ordinary text converter
 * to interpret them. The final payload replaces only exact checkpoint markers.
 */
export function nativeContextReplay(options: GenerateOptions, replayIdentity?: string): {
  options: GenerateOptions
  apply: (payload: unknown) => unknown
} {
  const windows = new Map<string, NativeContextBlock['output']>()
  const messages = options.messages.map((message) => {
    const native = message.content.find(block => block.type === 'native-context')
    if (native === undefined) return message
    if (message.source.kind !== 'plugin' || message.source.plugin !== 'compact') {
      throw new LlmError('Native context must come from a saved compaction checkpoint', 'UNSUPPORTED_CONTENT')
    }
    const sameConnection = native.replayIdentity === undefined
      ? native.provider === options.provider && replayIdentity === undefined
      : native.replayIdentity === replayIdentity
    if (message.content.length !== 1 || native.model !== options.model || !sameConnection) {
      throw new LlmError('Native context belongs to a different model connection; restore the original conversation before sending it.', 'NATIVE_CONTEXT_ROUTE_CHANGED')
    }
    const marker = `<dsh-native-context:${message.id}>`
    windows.set(marker, native.output)
    return { ...message, content: [{ type: 'text' as const, text: marker }] }
  })
  return {
    options: windows.size === 0 ? options : { ...options, messages },
    apply: (payload) => {
      if (windows.size === 0) return payload
      if (!record(payload) || !Array.isArray(payload.input)) {
        throw new LlmError('Native context requires a Responses input array', 'UNSUPPORTED_CONTENT')
      }
      let replaced = 0
      const input = payload.input.flatMap((item: unknown): unknown[] => {
        if (!record(item) || item.role !== 'user' || !Array.isArray(item.content) || item.content.length !== 1) return [item]
        const content: unknown = item.content[0]
        if (!record(content) || content.type !== 'input_text' || typeof content.text !== 'string') return [item]
        const window = windows.get(content.text)
        if (window === undefined) return [item]
        replaced += 1
        // Everything from the latest compaction item onward is the canonical
        // next window. The checkpoint builder already discarded older items.
        return [...window]
      })
      if (replaced !== windows.size) throw new LlmError('Native context checkpoint was not preserved by the request serializer', 'UNSUPPORTED_CONTENT')
      return { ...payload, input }
    },
  }
}

function count(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : undefined
}

const serverCompactionUnsupportedPatterns = [
  /context[_ -]?management.{0,100}(?:not support(?:ed)?|unsupported|not implemented|unrecognized|unknown|not allowed)/i,
  /(?:not support(?:ed)?|unsupported|not implemented|unrecognized|unknown|not allowed).{0,100}context[_ -]?management/i,
  /compact[_ -]?threshold.{0,100}(?:not support(?:ed)?|unsupported|not implemented|unrecognized|unknown|not allowed)/i,
  /(?:not support(?:ed)?|unsupported|not implemented|unrecognized|unknown|not allowed).{0,100}compact[_ -]?threshold/i,
  /server[_ -]?side compaction.{0,100}(?:not support(?:ed)?|unsupported|not implemented|unavailable)/i,
] as const

/** A rejected request that proves this Responses route lacks context management. */
function serverCompactionUnsupported(status: number, text: string): boolean {
  if (status !== 400 && status !== 422) return false
  return serverCompactionUnsupportedPatterns.some(pattern => pattern.test(text))
}

/**
 * Force one server-side checkpoint through the ordinary Responses endpoint.
 * DSH decides when to compact using the model's configured pressure threshold;
 * 1,000 is only the provider's minimum legal trigger for this dedicated call.
 */
export async function* compactResponses(
  model: Model<Api>, context: PiContext, options: GenerateOptions,
  apiKey: string | undefined, headers: Record<string, string>,
  apply: (payload: unknown) => unknown, replayIdentity?: string,
): AsyncGenerator<StreamChunk> {
  if (!supportsNativeCompaction(model, model.id)) throw new LlmError('This model route does not support native compaction', 'NATIVE_COMPACTION_UNSUPPORTED')
  const payload = apply({
    model: model.id,
    input: convertResponsesMessages(model, context, new Set(['openai', 'openai-codex', model.provider]), { includeSystemPrompt: false }),
    ...context.systemPrompt === undefined ? {} : { instructions: context.systemPrompt },
    store: false,
    stream: false,
    max_output_tokens: 16,
    context_management: [{ type: 'compaction', compact_threshold: 1000 }],
  })
  const endpoint = new URL(model.baseUrl)
  endpoint.pathname = `${endpoint.pathname.replace(/\/+$/, '')}/responses`
  const response = await fetch(endpoint, {
    method: 'POST',
    headers: { ...model.headers, ...headers, 'content-type': 'application/json',
      ...apiKey === undefined ? {} : { authorization: `Bearer ${apiKey}` } },
    body: JSON.stringify(payload),
    ...options.signal === undefined ? {} : { signal: options.signal },
  })
  const text = await response.text()
  if (!response.ok) {
    const unsupported = serverCompactionUnsupported(response.status, text)
    throw new LlmError(`Server-side compaction returned HTTP ${response.status}: ${text.slice(0,1200)}`,
      unsupported ? 'NATIVE_COMPACTION_UNSUPPORTED' : response.status === 429 ? 'RATE_LIMIT' : response.status === 401 || response.status === 403 ? 'AUTH' : 'NATIVE_COMPACTION_FAILED')
  }
  let data: unknown
  try { data = JSON.parse(text) } catch { throw new LlmError('The Responses endpoint returned invalid compaction JSON', 'NATIVE_COMPACTION_FAILED') }
  if (!record(data) || !Array.isArray(data.output) || data.output.length === 0
    || !data.output.every((item: unknown) => record(item) && typeof item.type === 'string')) {
    throw new LlmError('The Responses route returned an invalid native compaction window', 'NATIVE_COMPACTION_FAILED')
  }
  let checkpointIndex = -1
  for (let index = data.output.length - 1; index >= 0; index -= 1) {
    const item: unknown = data.output[index]
    if (record(item) && item.type === 'compaction'
      && typeof item.encrypted_content === 'string' && item.encrypted_content.length > 0) {
      checkpointIndex = index
      break
    }
  }
  // A successful response may already be billable. Fail closed instead of
  // issuing a second text-summary request and charging the user twice.
  if (checkpointIndex < 0) {
    throw new LlmError('The Responses route completed without an encrypted compaction item', 'NATIVE_COMPACTION_FAILED')
  }
  const output = data.output.slice(checkpointIndex) as Record<string, unknown>[]
  const rawUsage = record(data.usage) ? data.usage : {}
  const inputTokens = count(rawUsage.input_tokens)
  const outputTokens = count(rawUsage.output_tokens)
  const cached = record(rawUsage.input_tokens_details) ? count(rawUsage.input_tokens_details.cached_tokens) ?? 0 : 0
  if (inputTokens !== undefined && outputTokens !== undefined && cached <= inputTokens) {
    const usage: TokenUsage = { inputTokens: inputTokens - cached, outputTokens, cacheReadTokens: cached }
    yield { type: 'usage', usage }
  }
  const block: NativeContextBlock = {
    type: 'native-context', protocol: 'openai-responses',
    provider: options.provider, model: options.model,
    ...replayIdentity === undefined ? {} : { replayIdentity },
    ...options.sessionId === undefined ? {} : { sessionId: String(options.sessionId) },
    output,
    tokens: outputTokens && outputTokens > 0 ? outputTokens : Math.ceil(JSON.stringify(output).length / 3),
  }
  yield { type: 'block-start', index: 0, blockType: block.type }
  yield { type: 'block-end', index: 0, block }
  yield { type: 'finish', reason: { kind: 'stop' } }
}
