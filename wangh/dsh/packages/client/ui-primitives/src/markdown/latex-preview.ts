/** Lazy document-to-Markdown conversion; math rendering belongs to the shared renderer. */
import { parse } from '@unified-latex/unified-latex-util-parse'
import { unifiedLatexToMdast } from '@unified-latex/unified-latex-to-mdast'
import { htmlLike } from '@unified-latex/unified-latex-util-html-like'
import { toString } from 'hast-util-to-string'
import type { Root } from 'mdast'
import { mathToMarkdown } from 'mdast-util-math'
import { toMarkdown } from 'mdast-util-to-markdown'
import { unified } from 'unified'

/**
 * Convert document fragments through unified-latex, preserving inline and display math.
 * @param source - Bounded, completed LaTeX source.
 * @returns Markdown consumed by the shared message renderer.
 * @throws When parsing fails or conversion produces no previewable content.
 */
export function latexPreviewMarkdown(source: string): string {
  const tree = parse(source)
  const document = tree.content.find(node => node.type === 'environment' && node.env === 'document')
  const body = document?.type === 'environment' ? document.content : tree.content
  const title = [...tree.content, ...body].find(node => node.type === 'macro' && node.content === 'title')
  const titleContent = title?.type === 'macro'
    ? structuredClone(title.args?.find(arg => arg.openMark === '{')?.content ?? [])
    : []
  const hasMakeTitle = body.some(node => node.type === 'macro' && node.content === 'maketitle')
  const processor = unified().use(unifiedLatexToMdast, {
    macroReplacements: {
      // The library prints unknown macro arguments verbatim, including its internal
      // formatting tags. Title declarations need the same conversion as body text.
      title: node => hasMakeTitle
        ? { type: 'string', content: '' }
        : htmlLike({ tag: 'h1', content: node.args?.find(arg => arg.openMark === '{')?.content ?? [] }),
      maketitle: () => htmlLike({ tag: 'h1', content: titleContent }),
    },
    handlers: {
      span(state, node) {
        if (Array.isArray(node.properties.className) && node.properties.className.includes('inline-math')) {
          return { type: 'inlineMath', value: toString(node) }
        }
        return state.all(node)
      },
      div(state, node) {
        if (Array.isArray(node.properties.className) && node.properties.className.includes('display-math')) {
          return { type: 'math', value: toString(node) }
        }
        return state.all(node)
      },
    },
  })
  // unified-latex 1.8 mixes unist 2 and MDAST 4 types; runSync's declared
  // result retains the input type even though this plugin returns MDAST.
  const converted: object = processor.runSync(tree)
  const markdown = toMarkdown(converted as Root, { extensions: [mathToMarkdown()] })
  if (!markdown.trim()) throw new Error('Empty LaTeX preview')
  return markdown
}
