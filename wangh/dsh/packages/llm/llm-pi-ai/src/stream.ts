/**
 * pi-ai assistant event translation into the Harness streaming protocol.
 *
 * pi-ai tool-call arguments are parsed objects while the Harness keeps their
 * JSON representation or the complete malformed-argument diagnostic. pi-ai
 * reports failures as terminal stream events, mapped to Harness finish chunks.
 *
 * @module dsh-llm-pi-ai/stream
 */

import { brandString } from '@deepseek-ai/dsh-brand'
import { CONTEXT_WINDOW_EXCEEDED_CODE, EMPTY_RESPONSE_CODE, isContextWindowExceededError, isQuotaExceededError, LlmError, QUOTA_EXCEEDED_CODE } from '@deepseek-ai/dsh-llm'
import type { BuiltinLlmFailureCode, FinishReason, StreamChunk, TokenUsage, ToolCallId } from '@deepseek-ai/dsh-llm'
import { isContextOverflow } from '@earendil-works/pi-ai/utils/overflow'
import type { AssistantMessage, AssistantMessageEvent, Usage as PiUsage } from '@earendil-works/pi-ai'
import { toPiReplayState } from './replay.ts'

/**
 * Map pi-ai usage. Pi-ai's reasoning value is an informational subset of its
 * output count, so preserve it separately without changing the output total.
 * @param usage - cumulative usage from the terminal pi-ai event.
 * @returns harness counts with pi-ai's exact total; cache fields appear only
 *   when non-zero (pi-ai reports zeros, not absence).
 */
export function mapUsage(usage: PiUsage): TokenUsage {
  return {
    inputTokens: usage.input,
    outputTokens: usage.output,
    totalTokens: usage.totalTokens,
    ...usage.cacheRead > 0 ? { cacheReadTokens: usage.cacheRead } : {},
    ...usage.cacheWrite > 0 ? { cacheWriteTokens: usage.cacheWrite } : {},
    // pi-ai's shared Usage type initializes reasoning to 0 even for providers
    // that do not expose a breakdown. Omit that sentinel so legacy payloads
    // remain byte-compatible; the token-meter projection normalizes it to 0.
    ...usage.reasoning === undefined || usage.reasoning <= 0
      ? {} : { reasoningTokens: usage.reasoning },
  }
}

// pi-ai's SDK-backed providers render an HTTP failure as `<status> <body>`
// (Anthropic and OpenAI SDK `APIError`, pi-messages `<status> <statusText>: …`).
// The body can quote another hop's status, such as a gateway 500 that embeds its
// upstream's 401, so when a message leads with a status the status rules read
// only that status; other wordings scan the whole message.
const LEADING_HTTP_STATUS = /^[45]\d\d\b/

// XXX(pi-ai upstream): pi-ai flattens the caught error to `error.message`
// (api/anthropic-messages.js: `errorMessage = error instanceof Error ?
// error.message : JSON.stringify(error)`), discarding the original Error and its
// `cause` chain before it reaches us. undici carries the actionable transport
// detail on `cause` (e.g. `SocketError: other side closed`) but hands the fetch
// wrapper a bare `terminated`, so we are left pattern-matching terse words here.
// If pi-ai ever forwards the original Error (or a fetch/dispatcher hook that lets
// us capture the cause ourselves), classify on `code`/`cause` instead of text.
function classifyPiAiError(message: string): BuiltinLlmFailureCode {
  const statusSource = LEADING_HTTP_STATUS.exec(message)?.[0] ?? message
  if (/\b(?:401|403)\b/.test(statusSource)
    || (statusSource === message && /\b(?:authentication_error|permission_error|invalid_api_key|unauthorized|forbidden)\b|\bpermission denied\b/i.test(message))) return 'AUTH'
  if (isQuotaExceededError(message)) return QUOTA_EXCEEDED_CODE
  if (/\b429\b/.test(statusSource) || /rate.?limit/i.test(message)) return 'RATE_LIMIT'
  // A rejected request body (gateway or provider size cap): resending the
  // same request cannot succeed, so it is invalid, not transient.
  if (/\b413\b/.test(statusSource) || /failed to buffer the request body:\s*length limit exceeded|payload too large|request body too large/i.test(message)) return 'INVALID_REQUEST'
  if (/\b400\b/.test(statusSource) || /invalid.?request/i.test(message)) return 'INVALID_REQUEST'
  if (/\b5\d\d\b/.test(statusSource) || /\b(?:server_error|upstream_error)\b|\bupstream.?request.?failed\b|\bservice (?:is )?(?:temporarily )?unavailable\b|\bour servers are currently overloaded\b/i.test(message)) return 'SERVER'
  if (/(?:^|:\s*)(?:the )?(?:service is busy|server(?: is)? busy)(?:[.!](?:\s*Please (?:retry|try again) later[.!]?)?)?\s*$/i.test(message)) return 'SERVER'
  if (/\btime(?:d)?\s*out\b|timeout/i.test(message)) return 'TIMEOUT'
  // A stream truncated before the provider's terminal event: each pi-ai provider
  // throws its own wording when the wire closes mid-response without a terminal
  // event (`… stream ended before message_stop`, `… before a terminal response
  // event`, `… ended without a terminal event`, `Stream ended without
  // finish_reason`). The connection dropped mid-response, so this is a transport
  // truncation, not a model-level error.
  if (/stream ended (?:before|without)\b|\b(?:upstream_)?stream_read_error\b|\bstream was interrupted\b|\bhttp\/?2 stream failed\b|\bunable to forward upstream stream\b/i.test(message)) return 'TRANSPORT'
  if (/\b(?:network|connection|socket|fetch)\b|\bECONN[A-Z]+\b/i.test(message)
    || /\b(?:other side closed|HTTP2 request did not get a response|WebSocket closed unexpectedly)\b/i.test(message)
    || /\brequest to \S+ failed, reason:/i.test(message)
    // undici renders a mid-stream socket drop as a bare `terminated` (its
    // `cause` — the real SocketError — was flattened away upstream); Node's
    // stream layer says `Premature close`.
    || /\bterminated\b|premature close/i.test(message)) {
    return 'TRANSPORT'
  }
  return 'PI_AI_ERROR'
}

/**
 * Map a terminal pi-ai event to the harness finish reason.
 * @param message - the assistant message carried by the `done` or `error` event.
 * @param contextWindow - resolved catalog capacity supplied to pi-ai's failed-terminal overflow check.
 * @returns the mapped harness reason. Recognized overflow text on failed
 *   terminals maps to `CONTEXT_WINDOW_EXCEEDED`. Successful `stop`, `length`,
 *   and `toolUse` retain their finish reasons despite usage above the catalog
 *   window; a `stop` with no content blocks maps to an
 *   `EMPTY_RESPONSE` error, while terminal `pending` and `deferred` states map
 *   to non-retryable `PI_AI_ERROR` failures. `stream_read_error`, upstream stream
 *   interruptions, and forwarding failures map to `TRANSPORT`; service
 *   unavailability, overload, complete service/server busy messages, and provider
 *   server/upstream request errors map to `SERVER`. Node-fetch request failures
 *   and HTTP/2 stream failures map to `TRANSPORT`. Authentication, quota,
 *   rate-limit, and invalid-request classifications take precedence.
 */
export function mapStopReason(message: AssistantMessage, contextWindow?: number): FinishReason {
  const piAiOverflow = message.stopReason === 'error' && isContextOverflow(message, contextWindow)
  const harnessOverflow = message.stopReason === 'error'
    && message.errorMessage !== undefined
    && isContextWindowExceededError(message.errorMessage)
  if (piAiOverflow || harnessOverflow) {
    return {
      kind: 'error',
      failure: {
        message: message.errorMessage ?? `pi-ai detected context overflow for model "${message.model}"`,
        code: CONTEXT_WINDOW_EXCEEDED_CODE,
      },
    }
  }

  switch (message.stopReason) {
    case 'stop':
      // A terminal stop that produced no content blocks is a degenerate
      // provider completion, not a successful (empty) assistant message.
      if (message.content.length === 0) {
        return {
          kind: 'error',
          failure: {
            message: `model "${message.model}" returned a completed response with no content`,
            code: EMPTY_RESPONSE_CODE,
          },
        }
      }
      return { kind: 'stop' }
    case 'length': return { kind: 'max-tokens' }
    case 'toolUse': return { kind: 'tool-calls' }
    case 'pending': return {
      kind: 'error',
      failure: { message: `pi-ai stream for model "${message.model}" ended pending`, code: 'PI_AI_ERROR' satisfies BuiltinLlmFailureCode },
    }
    case 'deferred': return {
      kind: 'error',
      failure: { message: `pi-ai deferred response for model "${message.model}" is not supported`, code: 'PI_AI_ERROR' satisfies BuiltinLlmFailureCode },
    }
    case 'aborted': return {
      kind: 'aborted',
      failure: { message: message.errorMessage ?? 'pi-ai stream aborted', code: 'ABORTED' satisfies BuiltinLlmFailureCode },
    }
    case 'error': {
      const text = message.errorMessage ?? 'pi-ai stream error'
      return { kind: 'error', failure: { message: text, code: classifyPiAiError(text) } }
    }
  }
}

/**
 * Translate the pi-ai event stream into StreamChunks. pi-ai never throws
 * mid-stream — failures arrive as `error` events, which become error/aborted
 * `finish` chunks (the harness protocol's other error-delivery style).
 * @param events - one assistant turn's pi-ai event stream.
 * @param contextWindow - resolved catalog capacity supplied to pi-ai's failed-terminal overflow check.
 * @param callerSignal - caller cancellation state; an aborted caller makes any
 *   in-band terminal error an aborted finish.
 * @param requestedModel - request model identity recorded for durable replay.
 * @param replayIdentity - stable route-private identity; when present the replay projection uses v3.
 * @param prefixDigest - request-context digest recorded for durable replay.
 * @returns the harness chunks, ending with `usage` then `finish`; throws
 *   `LlmError` (`STREAM_CLOSED`) if the source ends without a terminal event, or
 *   `MALFORMED_RESPONSE` when completed tool arguments are invalid.
 *   Repeated tool IDs collapse to one call; conflicting repeats fail. Length-limited
 *   output retains its terminal reason so the assembler can discard incomplete calls.
 */
export async function* toStreamChunks(
  events: AsyncIterable<AssistantMessageEvent>,
  contextWindow?: number,
  callerSignal?: AbortSignal,
  requestedModel?: string,
  replayIdentity?: string,
  prefixDigest?: string,
): AsyncGenerator<StreamChunk> {
  // Compatible Responses gateways can repeat an item or change its output_index
  // on completion. One tool ID must still advertise exactly one executable call.
  const toolIds = new Map<number, { id: string; name: string }>()
  const toolIndexes = new Map<number, number>()
  const firstToolIndexes = new Map<string, number>()
  const completedTools = new Map<string, { name: string; arguments: string }>()
  const toolIndex = (index: number, id: string): number => {
    const known = toolIndexes.get(index)
    if (known !== undefined) return known
    const first = id.length === 0 ? index : firstToolIndexes.get(id) ?? index
    toolIndexes.set(index, first)
    if (id.length > 0) firstToolIndexes.set(id, first)
    return first
  }
  let argumentsError: string | undefined

  for await (const event of events) {
    switch (event.type) {
      case 'start':
        break
      case 'text_start':
        yield { type: 'block-start', index: event.contentIndex, blockType: 'text' }
        break
      case 'text_delta':
        yield { type: 'text-delta', index: event.contentIndex, text: event.delta }
        break
      case 'text_end':
        yield { type: 'block-end', index: event.contentIndex, block: { type: 'text', text: event.content } }
        break
      case 'thinking_start':
        yield { type: 'block-start', index: event.contentIndex, blockType: 'reasoning' }
        break
      case 'thinking_delta':
        yield { type: 'reasoning-delta', index: event.contentIndex, text: event.delta }
        break
      case 'thinking_end':
        yield { type: 'block-end', index: event.contentIndex, block: { type: 'reasoning', text: event.content } }
        break
      case 'toolcall_start': {
        // The id/name live on the partial's content at this index.
        const partial = event.partial.content[event.contentIndex]
        const id = partial?.type === 'toolCall' ? partial.id : ''
        const name = partial?.type === 'toolCall' ? partial.name : ''
        toolIds.set(event.contentIndex, { id, name })
        const index = toolIndex(event.contentIndex, id)
        if (index === event.contentIndex) yield { type: 'block-start', index, blockType: 'tool-call' }
        break
      }
      case 'toolcall_delta': {
        const known = toolIds.get(event.contentIndex)
        yield {
          type: 'tool-call-delta',
          index: toolIndexes.get(event.contentIndex) ?? event.contentIndex,
          id: brandString<ToolCallId>(known?.id ?? ''),
          ...known?.name !== undefined && known.name.length > 0 ? { name: known.name } : {},
          argumentsDelta: event.delta,
        }
        break
      }
      case 'toolcall_end': {
        if (event.toolCall.argumentsError !== undefined) {
          argumentsError ??= `Tool call "${event.toolCall.name}": ${event.toolCall.argumentsError}`
          break
        }
        const { id, name } = event.toolCall
        const args = JSON.stringify(event.toolCall.arguments)
        const completed = completedTools.get(id)
        if (completed !== undefined) {
          if (completed.name !== name || completed.arguments !== args) {
            throw new LlmError(`pi-ai repeated tool call "${id}" with different content`, 'INVALID_RESPONSE')
          }
          break
        }
        completedTools.set(id, { name, arguments: args })
        yield {
          type: 'block-end',
          index: toolIndex(event.contentIndex, id),
          block: {
            type: 'tool-call',
            id: brandString<ToolCallId>(id),
            name,
            // Error text includes the complete received arguments and remains
            // invalid JSON, so Harness tool validation cannot execute `{}`.
            arguments: args,
          },
        }
        break
      }
      case 'done':
        yield { type: 'usage', usage: mapUsage(event.message.usage) }
        if (argumentsError !== undefined && event.message.stopReason !== 'length') {
          throw new LlmError(argumentsError, 'MALFORMED_RESPONSE')
        }
        yield {
          type: 'finish',
          reason: mapStopReason(event.message, contextWindow),
          replayState: toPiReplayState({ ...event.message,
            content: event.message.content.filter((_, index) => (toolIndexes.get(index) ?? index) === index),
          }, requestedModel, replayIdentity, prefixDigest),
        }
        return
      case 'error':
        // In-stream error delivery (pi-ai's style) → error finish chunk
        // (the harness's other sanctioned error path besides throwing).
        yield { type: 'usage', usage: mapUsage(event.error.usage) }
        yield {
          type: 'finish',
          reason: mapStopReason(
            callerSignal?.aborted ? { ...event.error, stopReason: 'aborted' } : event.error,
            contextWindow,
          ),
        }
        return
      // no default: AssistantMessageEvent is pi-ai's closed union; a new
      // event type should fail compilation here via tsc's exhaustiveness
      // when one is added (switch covers all current variants).
    }
  }
  throw new LlmError('pi-ai event stream ended without done/error', 'STREAM_CLOSED')
}
