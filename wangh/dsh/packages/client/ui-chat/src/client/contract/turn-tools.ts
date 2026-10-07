import type { ConversationMatch } from '@deepseek-ai/dsh-client-ui-conversation/client'
import type { TurnToolUsage } from './chat-nodes.ts'

/** Fold one turn's root tool lifecycles without counting result events twice. */
export function deriveTurnToolUsage(matches: readonly ConversationMatch[]): TurnToolUsage {
  const calls = new Map<string, { name: string; start: number; end?: number; failed: boolean }>()
  for (const { event } of matches) {
    if (event.type === 'tool/call') {
      calls.set(String(event.data.callId), { name: event.data.name, start: event.time, failed: false })
    } else if (event.type === 'tool/result' && event.surfaceOp === 'append') {
      const call = calls.get(String(event.data.message.source.callId))
      if (call !== undefined) {
        call.end = event.time
        call.failed = event.data.message.isError === true
      }
    }
  }
  const names = new Map<string, number>()
  let failed = 0
  let unfinished = 0
  let durationMs = 0
  for (const call of calls.values()) {
    names.set(call.name, (names.get(call.name) ?? 0) + 1)
    if (call.end === undefined) unfinished += 1
    else durationMs += Math.max(0, call.end - call.start)
    if (call.failed) failed += 1
  }
  return { calls: calls.size, failed, unfinished, durationMs,
    tools: [...names].map(([name, count]) => ({ name, calls: count })) }
}
