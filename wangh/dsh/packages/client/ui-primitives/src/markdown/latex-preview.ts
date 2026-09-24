/** Lazy document-to-Markdown conversion; math rendering belongs to the shared renderer. */
import { parse } from '@unified-latex/unified-latex-util-parse'
import { convertToMarkdown } from '@unified-latex/unified-latex-to-mdast'

/**
 * Convert document fragments through unified-latex; formulas keep their TeX source.
 * @param source - Bounded, completed LaTeX source.
 * @returns Markdown consumed by the shared message renderer.
 * @throws When parsing fails or conversion produces no previewable content.
 */
export function latexPreviewMarkdown(source: string): string {
  const markdown = convertToMarkdown(parse(source), {})
  if (!markdown.trim()) throw new Error('Empty LaTeX preview')
  return markdown
}
