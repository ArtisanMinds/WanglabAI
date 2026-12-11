/** Localized copy adapters for Cordis-free Markdown primitives. */

import type { MarkdownLabels } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { ChatViewSlotProps } from './contract/slots.ts'

/**
 * Build the complete Markdown chrome copy for one locale revision.
 * @param t - Chat locale seat.
 * @returns Labels for code fences and footnotes.
 */
export function markdownLabels(t: ChatViewSlotProps['t']): MarkdownLabels {
  return {
    download: t('image.download'),
    code: { editor: { edit: t('codeBlock.edit'), save: t('codeBlock.save'), cancel: t('codeBlock.cancel'), saving: t('codeBlock.saving'), failed: t('codeBlock.failed') }, preview: { label: t('codeBlock.preview'), loading: t('codeBlock.previewLoading'), source: t('codeBlock.source'), failed: t('codeBlock.previewFailed'), expand: t('codeBlock.expand'), collapse: t('codeBlock.collapse') }, copyLabel: t('copy'), copiedLabel: t('copied'), toolbarLabels: { codeLabel: t('codeBlock.title'), wrapLabel: t('codeBlock.wrap'), unwrapLabel: t('codeBlock.unwrap') } },
    table: { copy: t('table.copy'), copied: t('copied'), download: t('table.download') },
    footnotes: t('markdown.footnotes'),
  }
}
