/** Lazy document-to-Markdown conversion; math rendering belongs to the shared renderer. */
import { parse } from '@unified-latex/unified-latex-util-parse'
import { unifiedLatexToMdast } from '@unified-latex/unified-latex-to-mdast'
import { htmlLike } from '@unified-latex/unified-latex-util-html-like'
import { toString } from 'hast-util-to-string'
import type { Root, RootContent } from 'mdast'
import { gfmToMarkdown } from 'mdast-util-gfm'
import { mathToMarkdown } from 'mdast-util-math'
import { toMarkdown } from 'mdast-util-to-markdown'
import { unified } from 'unified'
import { expandLatexDefinitions } from './latex-macros.ts'
import { resolveLatexReferences } from './latex-references.ts'

/**
 * Convert document fragments through unified-latex, preserving inline and display math.
 * User macro definitions are expanded first; citations, cross-references,
 * captions, footnotes, bibliographies, and tables become numbered Markdown.
 * @param source - Bounded, completed LaTeX source.
 * @returns Markdown consumed by the shared message renderer.
 * @throws When parsing fails or conversion produces no previewable content.
 */
export function latexPreviewMarkdown(source: string): string {
  const tree = parse(expandLatexDefinitions(source))
  const document = tree.content.find(node => node.type === 'environment' && node.env === 'document')
  const body = document?.type === 'environment' ? document.content : tree.content
  const title = [...tree.content, ...body].find(node => node.type === 'macro' && node.content === 'title')
  const titleContent = title?.type === 'macro'
    ? structuredClone(title.args?.find(arg => arg.openMark === '{')?.content ?? [])
    : []
  const hasMakeTitle = body.some(node => node.type === 'macro' && node.content === 'maketitle')
  const resolved = resolveLatexReferences(body, /[㐀-鿿]|\\usepackage(?:\[[^\]]*\])?\{(?:ctex|xeCJK)\}/.test(source))
  if (document?.type === 'environment') document.content = resolved
  else tree.content = resolved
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
  const converted = processor.runSync(tree) as object as Root
  dropEmptyTableRows(converted)
  const markdown = toMarkdown(converted, { extensions: [mathToMarkdown(), gfmToMarkdown()] })
  if (!markdown.trim()) throw new Error('Empty LaTeX preview')
  return markdown
}

/** Tabular rules and trailing row breaks convert to blank rows; the first content row is the header. */
function dropEmptyTableRows(node: Root | RootContent): void {
  if (!('children' in node)) return
  for (const child of node.children) {
    if (child.type === 'table') {
      const rows = child.children.filter(row => row.children.some(cell => toMarkdownText(cell).trim() !== ''))
      if (rows.length > 0) child.children = rows
    }
    dropEmptyTableRows(child)
  }
}

function toMarkdownText(node: RootContent): string {
  if ('value' in node && typeof node.value === 'string') return node.value
  return 'children' in node ? node.children.map(child => toMarkdownText(child)).join('') : ''
}
