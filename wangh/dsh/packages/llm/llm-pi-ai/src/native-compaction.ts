/** OpenAI Responses server-side compaction, reusing pi-ai's message serializer. */
import { convertResponsesMessages } from '@earendil-works/pi-ai/api/openai-responses-shared'
import { getCurrentSystemPrompt, normalizeContext } from '@earendil-works/pi-ai/utils/transcript'
import type { Api, Context as PiContext, Model } from '@earendil-works/pi-ai'
import { EventSourceParserStream } from 'eventsource-parser/stream'
import { CONTEXT_WINDOW_EXCEEDED_CODE, isContextWindowExceededError, LlmError, nativeContextHasPendingToolCalls } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions, NativeContextBlock, StreamChunk, TokenUsage } from '@deepseek-ai/dsh-llm'
import { estimateNativeContextTokens } from './native-context-tokens.ts'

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
  const messages = options.messages.map((message, index) => {
    const native = message.content.find(block => block.type === 'native-context')
    if (native === undefined) return message
    if (String(message.source?.kind) !== 'compact-checkpoint') {
      throw new LlmError('Native context must come from a saved compaction checkpoint', 'UNSUPPORTED_CONTENT')
    }
    const sameConnection = native.replayIdentity === undefined
      ? native.provider === options.provider && replayIdentity === undefined
      : native.replayIdentity === replayIdentity
    if (message.content.length !== 1 || native.model !== options.model || !sameConnection) {
      throw new LlmError('Native context belongs to a different model connection; restore the original conversation before sending it.', 'NATIVE_CONTEXT_ROUTE_CHANGED')
    }
    if (nativeContextHasPendingToolCalls(native.output, options.messages.slice(index + 1).flatMap(tail =>
      tail.role === 'tool' ? [tail.toolCallId] : []))) {
      throw new LlmError('Native context contains a tool call without an output; restore the original conversation before sending it.', 'INVALID_NATIVE_CONTEXT')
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
      if (nativeContextHasPendingToolCalls(input.filter(record))) {
        throw new LlmError('Native context contains a tool call without an output; restore the original conversation before sending it.', 'INVALID_NATIVE_CONTEXT')
      }
      return { ...payload, input }
    },
  }
}

function count(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : undefined
}

const serverCompactionUnsupportedPatterns = [
  /compaction_trigger.{0,100}(?:not support(?:ed)?|unsupported|not implemented|unrecognized|unknown|invalid|not allowed)/i,
  /(?:not support(?:ed)?|unsupported|not implemented|unrecognized|unknown|invalid|not allowed).{0,100}compaction_trigger/i,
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

/** Inspect the provider's error fields without matching echoed request metadata. */
function rejectsContext(error: unknown): boolean {
  return record(error) && [error.code, error.type, error.message].some(
    field => typeof field === 'string' && isContextWindowExceededError(field),
  )
}

/** Compatible relays can send a structured HTTP error or plain-text rejection. */
function rejectsHttpContext(text: string): boolean {
  let envelope: unknown
  try { envelope = JSON.parse(text) } catch (_invalidJson) { return isContextWindowExceededError(text) }
  return record(envelope) && rejectsContext(envelope.error ?? envelope)
}

/** A terminal Responses rejection may identify overflow as an error or incomplete reason. */
function rejectsResponseContext(response: Record<string, unknown>): boolean {
  return rejectsContext(response.error) || (record(response.incomplete_details)
    && typeof response.incomplete_details.reason === 'string'
    && isContextWindowExceededError(response.incomplete_details.reason))
}

/** Read a terminal Responses event; a disconnected stream cannot commit a checkpoint. */
async function readCompactionResponse(response: Response, onProgress?: () => void): Promise<unknown> {
  if (!response.headers.get('content-type')?.includes('text/event-stream')) {
    try { return await response.json() } catch (_invalidJson) {
      throw new LlmError('The Responses endpoint returned invalid compaction JSON', 'NATIVE_COMPACTION_FAILED')
    }
  }
  if (response.body === null) throw new LlmError('The compaction stream is empty', 'NATIVE_COMPACTION_FAILED')
  const events = response.body.pipeThrough(new TextDecoderStream()).pipeThrough(new EventSourceParserStream())
  const items = new Map<number, Record<string, unknown>>()
  for await (const frame of events) {
    if (frame.data === '[DONE]') break
    let event: unknown
    try { event = JSON.parse(frame.data) } catch (_invalidEvent) {
      throw new LlmError('The compaction stream contains invalid JSON', 'NATIVE_COMPACTION_FAILED')
    }
    if (!record(event)) throw new LlmError('The compaction stream contains an invalid event', 'NATIVE_COMPACTION_FAILED')
    if (compactionProgress(event)) onProgress?.()
    if (event.type === 'response.output_item.done' && Number.isSafeInteger(event.output_index) && record(event.item)) {
      items.set(event.output_index as number, event.item)
    }
    if (event.type === 'error' || event.type === 'response.failed') {
      const overflow = event.type === 'error' ? rejectsContext(event.error ?? event)
        : record(event.response) && rejectsResponseContext(event.response)
      throw new LlmError(`The compaction stream failed: ${JSON.stringify(event).slice(0, 1200)}`,
        overflow ? CONTEXT_WINDOW_EXCEEDED_CODE : 'NATIVE_COMPACTION_FAILED')
    }
    if ((event.type === 'response.completed' || event.type === 'response.incomplete') && record(event.response)) {
      const data = event.response
      // Some compatible routes only include the native item in output_item.done.
      if (Array.isArray(data.output)) {
        for (const [index, terminal] of data.output.entries()) {
          const streamed = items.get(index)
          if (record(terminal)) {
            items.set(index, streamed !== undefined && streamed.type === terminal.type && streamed.id === terminal.id
              ? { ...streamed, ...terminal } : terminal)
          }
        }
      }
      const output = [...items.entries()].sort(([a], [b]) => a - b).map(([, item]) => item)
      return { ...data, output }
    }
  }
  throw new LlmError('The compaction stream ended before a terminal response', 'NATIVE_COMPACTION_FAILED')
}

/** Recognized Responses progress with the associated response, item, part, or nonempty delta. */
function compactionProgress(event: Record<string, unknown>): boolean {
  switch (event.type) {
    case 'response.created':
    case 'response.in_progress': return record(event.response)
      && typeof event.response.id === 'string' && event.response.id.length > 0
    case 'response.output_item.added':
    case 'response.output_item.done': return count(event.output_index) !== undefined
      && record(event.item) && typeof event.item.type === 'string'
    case 'response.content_part.added':
    case 'response.content_part.done':
    case 'response.reasoning_summary_part.added':
    case 'response.reasoning_summary_part.done': return count(event.output_index) !== undefined
      && record(event.part) && typeof event.part.type === 'string'
    case 'response.output_text.delta':
    case 'response.reasoning_text.delta':
    case 'response.reasoning_summary_text.delta':
    case 'response.function_call_arguments.delta':
    case 'response.custom_tool_call_input.delta': return count(event.output_index) !== undefined
      && typeof event.delta === 'string' && event.delta.length > 0
    default: return false
  }
}

/**
 * Request a standalone checkpoint using Codex's Responses compaction trigger.
 * Automatic context management may compact and then continue generation; the
 * explicit trigger finishes at the checkpoint without sampling a normal reply.
 */
export async function* compactResponses(
  model: Model<Api>, context: PiContext, options: GenerateOptions,
  apiKey: string | undefined, headers: Record<string, string>,
  apply: (payload: unknown) => unknown, replayIdentity?: string,
  onProgress?: () => void,
): AsyncGenerator<StreamChunk> {
  if (!supportsNativeCompaction(model, model.id)) throw new LlmError('This model route does not support native compaction', 'NATIVE_COMPACTION_UNSUPPORTED')
  const transcript = normalizeContext(context)
  const instructions = getCurrentSystemPrompt(transcript.messages)
  const replayed = apply({
    model: model.id,
    input: convertResponsesMessages(model, normalizeContext({
      messages: context.messages.filter(message => message.role !== 'system'),
    }), new Set(['openai', 'openai-codex', model.provider])),
    ...instructions.length === 0 ? {} : { instructions },
    store: false,
    stream: true,
    tool_choice: 'none',
  })
  if (!record(replayed) || !Array.isArray(replayed.input)) {
    throw new LlmError('Native compaction requires a Responses input array', 'UNSUPPORTED_CONTENT')
  }
  const input: unknown[] = replayed.input
  const payload = { ...replayed, input: [...input, { type: 'compaction_trigger' }] }
  const endpoint = new URL(model.baseUrl)
  endpoint.pathname = `${endpoint.pathname.replace(/\/+$/, '')}/responses`
  const response = await fetch(endpoint, {
    method: 'POST',
    headers: { ...model.headers, ...headers, 'content-type': 'application/json',
      ...apiKey === undefined ? {} : { authorization: `Bearer ${apiKey}` } },
    body: JSON.stringify(payload),
    ...options.signal === undefined ? {} : { signal: options.signal },
  })
  if (!response.ok) {
    const text = await response.text()
    if ((response.status === 400 || response.status === 422) && rejectsHttpContext(text)) {
      throw new LlmError(`Server-side compaction returned HTTP ${response.status}: ${text.slice(0,1200)}`,
        CONTEXT_WINDOW_EXCEEDED_CODE)
    }
    const unsupported = serverCompactionUnsupported(response.status, text)
    throw new LlmError(`Server-side compaction returned HTTP ${response.status}: ${text.slice(0,1200)}`,
      unsupported ? 'NATIVE_COMPACTION_UNSUPPORTED' : response.status === 429 ? 'RATE_LIMIT' : response.status === 401 || response.status === 403 ? 'AUTH' : 'NATIVE_COMPACTION_FAILED')
  }
  const data = await readCompactionResponse(response, onProgress)
  if (record(data) && rejectsResponseContext(data)) {
    throw new LlmError(`The Responses route rejected the compaction context: ${JSON.stringify(data).slice(0, 1200)}`,
      CONTEXT_WINDOW_EXCEEDED_CODE)
  }
  if (!record(data) || !Array.isArray(data.output) || data.output.length === 0
    || !data.output.every((item: unknown) => record(item) && typeof item.type === 'string')) {
    throw new LlmError('The Responses route returned an invalid native compaction window', 'NATIVE_COMPACTION_FAILED')
  }
  let checkpointIndex = -1
  for (let index = data.output.length - 1; index >= 0; index -= 1) {
    const item: unknown = data.output[index]
    if (record(item) && (item.type === 'compaction' || item.type === 'compaction_summary' || item.type === 'context_compaction')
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
  const output = (data.output.slice(checkpointIndex) as Record<string, unknown>[]).map(item =>
    item.type === 'compaction_summary' ? { ...item, type: 'compaction' } : item)
  if (nativeContextHasPendingToolCalls(output)) {
    throw new LlmError('The Responses compaction window contains a tool call without an output', 'NATIVE_COMPACTION_FAILED')
  }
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
    tokens: estimateNativeContextTokens(output),
  }
  yield { type: 'block-start', index: 0, blockType: block.type }
  yield { type: 'block-end', index: 0, block }
  yield { type: 'finish', reason: { kind: 'stop' } }
}
