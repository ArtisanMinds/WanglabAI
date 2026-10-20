/** Recover exhausted SDK output budgets before dispatching a one-token request. */

import type { Api, Context, Model } from '@earendil-works/pi-ai'
import { clampMaxTokensToContext } from '@earendil-works/pi-ai/api/simple-options'
import { normalizeContext } from '@earendil-works/pi-ai/utils/transcript'
import { CONTEXT_WINDOW_EXCEEDED_CODE, IMAGE_OFFLOAD_REQUIRED_CODE, LlmError, offloadedImageText } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions } from '@deepseek-ai/dsh-llm'

/**
 * Check the same output clamp the installed SDK applies to the converted request.
 * Summary calls reserve their declared budget; ordinary calls reject only an
 * exhausted budget. Image-heavy summaries use the existing durable offload retry.
 * @param model - exact SDK model and capacity used for dispatch.
 * @param context - fully converted SDK request, including image occurrences.
 * @param options - source request and its explicit output budget.
 * @throws when the context needs compaction or image offload before dispatch.
 */
export function assertContextOutputBudget(model: Model<Api>, context: Context, options: GenerateOptions): void {
  const requested = Math.min(options.maxTokens ?? model.maxTokens, model.maxTokens)
  if (requested <= 1 || options.nativeCompaction === true) return
  const minimum = options.purpose === 'compaction' ? requested : 2
  const transcript = normalizeContext(context)
  if (clampMaxTokensToContext(model, transcript, requested) >= minimum) return

  if (options.purpose === 'compaction') {
    const images = options.messages.flatMap(message => message.content.flatMap(block =>
      block.type === 'image' && block.offloaded !== true ? [block.attachment] : []))
    for (let count = 1; count <= images.length; count += 1) {
      let occurrence = 0
      const messages = transcript.messages.map((message) => {
        if (message.role !== 'user' && message.role !== 'toolResult' || typeof message.content === 'string') return message
        return { ...message, content: message.content.map((block) => {
          if (block.type !== 'image') return block
          const ref = images[occurrence++]
          return occurrence <= count && ref !== undefined
            ? { type: 'text' as const, text: offloadedImageText(ref) } : block
        }) }
      })
      if (clampMaxTokensToContext(model, { ...transcript, messages }, requested) < minimum) continue
      throw new LlmError('Summary images leave insufficient SDK output budget; offload older occurrences and retry.',
        IMAGE_OFFLOAD_REQUIRED_CODE, { offloadImages: count })
    }
  }
  throw new LlmError('The SDK context estimate leaves insufficient output budget; compact the conversation before retrying.',
    CONTEXT_WINDOW_EXCEEDED_CODE)
}
