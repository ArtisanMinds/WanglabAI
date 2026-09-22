/** Reuse durable request headers for historical usage, without per-token history scans. */
import type { Context } from '@deepseek-ai/cordis'
import type { AssistantRequestConfig, ConversationNodeDefinition } from '@deepseek-ai/dsh-client-runtime/client'

declare module '@deepseek-ai/dsh-client-runtime/client' {
  interface ConversationStepDataMap {
    'assistant-request-config': AssistantRequestConfig
  }
}

/** Index recorded routing settings without rendering a conversation row. */
export const usageRequestHeaderDefinition: ConversationNodeDefinition<AssistantRequestConfig> = {
  kind: 'usage-request-header',
  match: event => event.type === 'request/header' ? { id: String(event.seq), role: 'start' } : null,
  start: (_context, match) => {
    if (match.event.type !== 'request/header') throw new Error('Expected a request header')
    return match.event.data.header.config
  },
  update: context => context.state,
  publication: () => 'none',
}

/** Attach the settings in effect for a historical assistant response. */
export const usageRequestConfigDefinition: ConversationNodeDefinition<{ config: AssistantRequestConfig | undefined }> = {
  kind: 'assistant-request-config',
  match: event => event.type === 'assistant/message' && event.data.textEditSeq === undefined
    ? { id: String(event.seq), role: 'start' } : null,
  start: (_context, _match, reader) => ({ config: reader.previous<AssistantRequestConfig>('usage-request-header')?.state }),
  update: context => context.state,
  publication: () => 'none',
  buildLocationData: (context, scope) => {
    const event = context.start?.event
    const config = context.state?.config
    return scope !== 'step' || event?.type !== 'assistant/message' || config === undefined ? null : {
      kind: 'step', turn: event.data.turn, step: event.data.step,
      key: 'assistant-request-config', value: config,
    }
  },
}

export function registerUsageRequestConfig(ctx: Context): void {
  ctx.conversationEvents.register(usageRequestHeaderDefinition)
  ctx.conversationEvents.register(usageRequestConfigDefinition)
}
