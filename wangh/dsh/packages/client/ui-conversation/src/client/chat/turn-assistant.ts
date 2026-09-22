import type { AssistantBlock } from '@deepseek-ai/dsh-client-runtime/client'

/**
 * Collect visible prose from one Assistant lifecycle.
 * @param blocks - Assistant content blocks.
 * @returns concatenated text, or visible reasoning when the provider returned no prose.
 */
export function assistantText(blocks: readonly AssistantBlock[]): string {
  const text = blocks.flatMap(block => block.kind === 'text' ? [block.text] : []).join('')
  return text.trim() !== '' ? text : blocks.flatMap(block => block.kind === 'reasoning' ? [block.text] : []).join('')
}
